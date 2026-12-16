"""
Keep Path of Building's frame loop running while the MCP talks to it.

Why: the bridge addon polls its TCP socket from PoB's OnFrame callback, and
PoB (SimpleGraphic) only runs a frame when its window receives messages. A
backgrounded, idle PoB therefore accepts the TCP connection (the OS does that)
but never reads the request, and every bridge call times out at 0% CPU.

How: while a command is in flight, and for a short linger afterwards so PoB
can finish the recalculation a command scheduled (build.buildFlag), a daemon
thread posts WM_MOUSEMOVE to the PoB window every 50 ms. PostMessage queues
the message without focusing the window or moving the real cursor.

One pump per bridge port: with two PoB instances open (the addon falls back
from 49085 to 49086-49088), each pump must drive the PoB that owns *its*
port, or the other instance never reads its requests. A pump finds its window
from the PID listening on the port (GetExtendedTcpTable), and falls back to
the first PoB window only when that PID can't be found.

Windows-only; on other platforms every function here is a no-op.

Data flow: PoBClient._send_command -> keepalive(port=...) -> FramePump for
that port -> pump thread -> pid_listening_on(port) -> find_pob_window(pid)
-> PostMessageW(hwnd, WM_MOUSEMOVE) -> PoB OnFrame -> bridge poll.
The port->PID->hwnd lookup is cached; it is redone on each keepalive (to
catch PoB restarting on the same port) and when the cached window dies.
"""

from __future__ import annotations

import logging
import socket
import struct
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

WM_MOUSEMOVE = 0x0200
WINDOW_TITLE_SUFFIX = "Path of Building (PoE2)"
RENDER_CLASS_PREFIX = "GLFW"  # SimpleGraphic's render window ("GLFW30")
CONSOLE_CLASS = "SimpleGraphic Console Class"  # same title; messages here do nothing
INTERVAL_S = 0.05
LINGER_S = 1.5
RESOLVE_RETRY_S = 1.0  # while no window is found, look again at most this often

AF_INET = 2
TCP_TABLE_OWNER_PID_LISTENER = 3
ERROR_INSUFFICIENT_BUFFER = 122
_ROW_SIZE = 24  # MIB_TCPROW_OWNER_PID: six DWORDs


def parse_tcp_owner_pid_table(buf: bytes) -> List[Tuple[str, int, int]]:
    """Rows of a MIB_TCPTABLE_OWNER_PID buffer as (local_addr, local_port, pid).

    Layout: DWORD dwNumEntries, then rows of six DWORDs (state, local addr,
    local port, remote addr, remote port, owning pid). The address and port
    are in network byte order: the address bytes read straight off as a
    dotted quad, and the port is the first two bytes, big-endian. The other
    fields are host (little-endian) DWORDs.
    """
    if len(buf) < 4:
        return []
    (count,) = struct.unpack_from("<I", buf, 0)
    count = min(count, (len(buf) - 4) // _ROW_SIZE)  # never read past the buffer
    rows = []
    for i in range(count):
        off = 4 + i * _ROW_SIZE
        addr = socket.inet_ntoa(buf[off + 4 : off + 8])
        (port,) = struct.unpack_from(">H", buf, off + 8)
        (pid,) = struct.unpack_from("<I", buf, off + 20)
        rows.append((addr, port, pid))
    return rows


def _listener_table() -> Optional[bytes]:
    """Raw IPv4 TCP listener table with owning PIDs, or None on failure."""
    import ctypes

    get_table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    size = ctypes.c_ulong(0)
    # Size probe, then fetch; retry if the table grew between the two calls.
    for _ in range(3):
        buf = ctypes.create_string_buffer(max(size.value, 4))
        ret = get_table(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_LISTENER, 0)
        if ret == 0:
            return buf.raw[: size.value]
        if ret != ERROR_INSUFFICIENT_BUFFER:
            logger.debug("GetExtendedTcpTable failed: %s", ret)
            return None
    return None


def pid_listening_on(port: int, host: str = "127.0.0.1") -> Optional[int]:
    """PID of the process listening on ``host:port`` (TCP/IPv4), or None.

    A listener on 0.0.0.0 also counts; an exact address match wins.
    Windows-only: None elsewhere or on any failure.
    """
    if sys.platform != "win32":
        return None
    try:
        table = _listener_table()
    except (OSError, AttributeError, ValueError) as exc:
        logger.debug("TCP table lookup failed: %s", exc)
        return None
    if not table:
        return None
    wildcard = None
    for addr, row_port, pid in parse_tcp_owner_pid_table(table):
        if row_port != port:
            continue
        if addr == host:
            return pid
        if addr == "0.0.0.0":
            wildcard = pid
    return wildcard


def find_pob_window(pid: Optional[int] = None) -> Optional[int]:
    """Handle of PoB's render window, or None.

    PoB opens two top-level windows with the same title: the SimpleGraphic
    console and the GLFW render window. Only messages to the render window
    drive OnFrame, and EnumWindows returns them in z-order, so match on the
    window class, not just the title. Works while PoB is minimized.

    With ``pid``, only windows owned by that process count, so each PoB
    instance can be driven separately. Without it, the first PoB in z-order.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    render, fallback = [], []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        if pid is not None:
            owner = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != pid:
                return True
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if not buf.value.endswith(WINDOW_TITLE_SUFFIX):
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value.startswith(RENDER_CLASS_PREFIX):
            render.append(hwnd)
        elif cls.value != CONSOLE_CLASS:
            fallback.append(hwnd)
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    found = render or fallback
    return found[0] if found else None


def _window_alive(hwnd: int) -> bool:
    import ctypes

    return bool(ctypes.windll.user32.IsWindow(hwnd))


def _post_mousemove(hwnd: int) -> None:
    import ctypes

    ctypes.windll.user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, 0x00100010)


class FramePump:
    """Posts WM_MOUSEMOVE to one PoB until a deadline that each call pushes forward.

    ``port`` selects the PoB that listens on that bridge port; None drives
    the first PoB window found (the pre-multi-instance behaviour).
    """

    def __init__(
        self,
        linger_s: float = LINGER_S,
        interval_s: float = INTERVAL_S,
        port: Optional[int] = None,
    ):
        self.linger_s = linger_s
        self.interval_s = interval_s
        self.port = port
        self._deadline = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._pid: Optional[int] = None
        self._recheck = True  # re-read the port's PID on the next tick
        self._next_resolve = 0.0
        self.enabled = sys.platform == "win32"

    def keepalive(self, seconds: Optional[float] = None) -> None:
        """Pump for at least ``seconds`` (default: linger) from now."""
        if not self.enabled:
            return
        with self._lock:
            self._deadline = max(self._deadline, time.monotonic() + (seconds or self.linger_s))
            self._recheck = True
            self._wake.set()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name=f"pob-frame-pump-{self.port}", daemon=True
                )
                self._thread.start()

    def _resolve(self) -> None:
        """Point ``_hwnd`` at the PoB that owns ``port`` (cheap when unchanged)."""
        pid = pid_listening_on(self.port) if self.port is not None else None
        hwnd_ok = bool(self._hwnd) and _window_alive(self._hwnd)
        # Keep a live window when the PID is unchanged, or when the lookup
        # failed this time (don't jump to another PoB on a transient miss).
        if hwnd_ok and (pid == self._pid or pid is None):
            return
        self._pid = pid
        if pid is not None:
            # Only this PoB's window: posting to another instance is the bug.
            self._hwnd = find_pob_window(pid)
        else:
            self._hwnd = find_pob_window()
        if not self._hwnd:
            logger.debug("PoB window for port %s (pid %s) not found", self.port, pid)

    def _tick(self) -> None:
        """One pump step: refresh the target if needed, then post one message."""
        now = time.monotonic()
        with self._lock:
            recheck, self._recheck = self._recheck, False
        # A window that died is looked up again at once; while none is found
        # at all, retry at most every RESOLVE_RETRY_S instead of every tick.
        died = bool(self._hwnd) and not _window_alive(self._hwnd)
        missing = not self._hwnd and now >= self._next_resolve
        if recheck or died or missing:
            self._resolve()
            self._next_resolve = now + RESOLVE_RETRY_S
        if self._hwnd:
            _post_mousemove(self._hwnd)

    def _idle_wait(self) -> bool:
        """Block until the next keepalive. Returns False when the thread should exit."""
        with self._lock:
            if self._deadline > time.monotonic():
                return True
            # Cleared under the lock that keepalive() sets it under, so a
            # keepalive arriving between the check and the wait is never lost.
            self._wake.clear()
        if self._wake.wait(timeout=30):
            return True
        with self._lock:
            if self._deadline > time.monotonic():
                return True
            self._thread = None
            return False

    def _run(self) -> None:
        while True:
            with self._lock:
                active = self._deadline > time.monotonic()
            if not active:
                if not self._idle_wait():
                    return
                continue
            try:
                self._tick()
            except OSError as exc:  # never let a Win32 hiccup kill the pump
                logger.debug("frame pump tick failed: %s", exc)
            time.sleep(self.interval_s)


_PUMPS: Dict[Optional[int], FramePump] = {}
_PUMPS_LOCK = threading.Lock()


def get_pump(port: Optional[int] = None) -> FramePump:
    """The process-wide pump for ``port`` (None = any PoB window)."""
    with _PUMPS_LOCK:
        pump = _PUMPS.get(port)
        if pump is None:
            pump = _PUMPS[port] = FramePump(port=port)
        return pump


def keepalive(seconds: Optional[float] = None, port: Optional[int] = None) -> None:
    """Keep the PoB listening on ``port`` running frames for ``seconds``."""
    get_pump(port).keepalive(seconds)
