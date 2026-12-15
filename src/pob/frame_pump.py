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

Windows-only; on other platforms every function here is a no-op.

Data flow: PoBClient._send_command -> FramePump.keepalive() -> pump thread
-> PostMessageW(hwnd, WM_MOUSEMOVE) -> PoB OnFrame -> bridge poll.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

WM_MOUSEMOVE = 0x0200
WINDOW_TITLE_SUFFIX = "Path of Building (PoE2)"
RENDER_CLASS_PREFIX = "GLFW"  # SimpleGraphic's render window ("GLFW30")
CONSOLE_CLASS = "SimpleGraphic Console Class"  # same title; messages here do nothing
INTERVAL_S = 0.05
LINGER_S = 1.5


def find_pob_window() -> Optional[int]:
    """Handle of PoB's render window, or None.

    PoB opens two top-level windows with the same title: the SimpleGraphic
    console and the GLFW render window. Only messages to the render window
    drive OnFrame, and EnumWindows returns them in z-order, so match on the
    window class, not just the title. Works while PoB is minimized.
    """
    if sys.platform != "win32":
        return None
    import ctypes

    user32 = ctypes.windll.user32
    render, fallback = [], []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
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


class FramePump:
    """Posts WM_MOUSEMOVE to PoB until a deadline that each call pushes forward."""

    def __init__(self, linger_s: float = LINGER_S, interval_s: float = INTERVAL_S):
        self.linger_s = linger_s
        self.interval_s = interval_s
        self._deadline = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self.enabled = sys.platform == "win32"

    def keepalive(self, seconds: Optional[float] = None) -> None:
        """Pump for at least ``seconds`` (default: linger) from now."""
        if not self.enabled:
            return
        with self._lock:
            self._deadline = max(self._deadline, time.monotonic() + (seconds or self.linger_s))
            self._wake.set()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="pob-frame-pump", daemon=True
                )
                self._thread.start()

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
        import ctypes

        post = ctypes.windll.user32.PostMessageW
        is_window = ctypes.windll.user32.IsWindow
        while True:
            with self._lock:
                active = self._deadline > time.monotonic()
            if not active:
                if not self._idle_wait():
                    return
                continue
            if not self._hwnd or not is_window(self._hwnd):
                self._hwnd = find_pob_window()
                if not self._hwnd:
                    logger.debug("PoB window not found; frame pump idle this tick")
            if self._hwnd:
                post(self._hwnd, WM_MOUSEMOVE, 0, 0x00100010)
            time.sleep(self.interval_s)


_PUMP = FramePump()


def keepalive(seconds: Optional[float] = None) -> None:
    """Module-level pump shared by every PoBClient in the process."""
    _PUMP.keepalive(seconds)
