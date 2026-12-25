"""
Frame pump that keeps PoB's OnFrame (and so the bridge) running in the background.

No live PoB needed: the window, PID and PostMessage calls are stubbed, so
nothing here ever messages a real window or connects to a real bridge.
"""

import socket
import struct
import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pob import frame_pump
from src.pob.frame_pump import FramePump


def _quiesce(pumps) -> None:
    """Expire each pump and wait until its thread is parked or gone.

    A pump clears ``_wake`` only once it has stopped ticking, so after this no
    thread can call into the next test's stubs.
    """
    for pump in pumps:
        with pump._lock:
            pump._deadline = 0.0
        give_up = time.monotonic() + 5
        while pump._wake.is_set() and pump._thread is not None and pump._thread.is_alive():
            assert time.monotonic() < give_up, "frame pump thread did not stop"
            time.sleep(0.005)


@pytest.fixture(autouse=True)
def _no_leaked_pumps(monkeypatch):
    """Stop pump threads between tests.

    A pump outlives the test that started it (up to its deadline) and looks its
    helpers up in the module, so it used to post to a later test's fake window.
    Setup covers pumps started by other test files through the client.
    """
    _quiesce(list(frame_pump._PUMPS.values()))
    started = []
    real_init = FramePump.__init__

    def tracked_init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        started.append(self)

    monkeypatch.setattr(FramePump, "__init__", tracked_init)
    yield
    _quiesce(started)


@pytest.fixture(autouse=True)
def _no_real_win32(monkeypatch, _no_leaked_pumps):
    """Never post to, or probe, a real window from these tests."""
    monkeypatch.setattr(frame_pump, "_post_mousemove", lambda hwnd: None)
    monkeypatch.setattr(frame_pump, "_window_alive", lambda hwnd: False)
    monkeypatch.setattr(frame_pump, "_PUMPS", {})


def test_disabled_pump_is_a_noop():
    pump = FramePump()
    pump.enabled = False
    pump.keepalive(5)
    assert pump._thread is None
    assert pump._deadline == 0.0


@pytest.mark.skipif(sys.platform != "win32", reason="pump only runs on Windows")
def test_keepalive_extends_deadline_and_reuses_thread(monkeypatch):
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda pid=None: None)
    pump = FramePump(linger_s=0.2, interval_s=0.01)
    pump.keepalive()
    first_thread, first_deadline = pump._thread, pump._deadline
    assert first_thread is not None and first_thread.is_alive()

    pump.keepalive(5)  # a longer request extends the deadline...
    assert pump._deadline > first_deadline + 4
    pump.keepalive(0.1)  # ...and a shorter one never shortens it
    assert pump._deadline > first_deadline + 4
    assert pump._thread is first_thread  # one thread, not one per call


@pytest.mark.skipif(sys.platform != "win32", reason="pump only runs on Windows")
def test_pump_goes_idle_after_deadline(monkeypatch):
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda pid=None: None)
    pump = FramePump(linger_s=0.05, interval_s=0.01)
    pump.keepalive()
    time.sleep(0.3)
    assert pump._deadline <= time.monotonic()
    assert not pump._wake.is_set()  # parked waiting for the next keepalive


@pytest.mark.skipif(sys.platform != "win32", reason="pump only runs on Windows")
def test_quiesced_pump_stops_posting(monkeypatch):
    """A pump with seconds left must not reach stubs installed after it."""
    monkeypatch.setattr(frame_pump, "RESOLVE_RETRY_S", 0.0)
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda pid=None: None)
    pump = FramePump(interval_s=0.001)
    pump.keepalive(30)
    _quiesce([pump])

    lookups = []
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda pid=None: lookups.append(pid))
    time.sleep(0.1)
    assert lookups == []


def test_client_send_triggers_keepalive(monkeypatch):
    from src.pob.client import PoBClient, PoBConnectionError

    calls = []
    monkeypatch.setattr(
        frame_pump,
        "keepalive",
        lambda seconds=None, port=None: calls.append((seconds, port)),
    )
    client = PoBClient(port=1, timeout=0.2)  # nothing listens on port 1
    with pytest.raises(PoBConnectionError):
        client.ping()
    assert calls and calls[0][0] >= 0.2
    assert calls[0][1] == 1  # the pump for this client's port


# --- two PoB instances: each port's pump drives only its own window ---------

PORT_A, PORT_B = 49085, 49086
PID_A, PID_B = 1111, 2222
HWND_A, HWND_B = 0xA0, 0xB0


@pytest.fixture
def two_pobs(monkeypatch):
    """Two fake PoBs; B is on top in z-order (the most recently raised)."""
    state = {
        "listeners": {PORT_A: PID_A, PORT_B: PID_B},
        "windows": {PID_A: HWND_A, PID_B: HWND_B},
        "alive": {HWND_A, HWND_B},
        "posts": [],
        "pid_lookups": 0,
    }

    def pid_listening_on(port, host="127.0.0.1"):
        state["pid_lookups"] += 1
        return state["listeners"].get(port)

    def find_pob_window(pid=None):
        if pid is None:  # old behaviour: first PoB in z-order
            return HWND_B if HWND_B in state["alive"] else None
        hwnd = state["windows"].get(pid)
        return hwnd if hwnd in state["alive"] else None

    monkeypatch.setattr(frame_pump, "pid_listening_on", pid_listening_on)
    monkeypatch.setattr(frame_pump, "find_pob_window", find_pob_window)
    monkeypatch.setattr(frame_pump, "_window_alive", lambda h: h in state["alive"])
    monkeypatch.setattr(frame_pump, "_post_mousemove", lambda h: state["posts"].append(h))
    return state


def test_each_port_pumps_only_its_own_pob(two_pobs):
    pump_a, pump_b = FramePump(port=PORT_A), FramePump(port=PORT_B)
    for _ in range(3):
        pump_a._tick()
    assert two_pobs["posts"] == [HWND_A] * 3  # not B, though B is on top

    two_pobs["posts"].clear()
    for _ in range(3):
        pump_b._tick()
    assert two_pobs["posts"] == [HWND_B] * 3


def test_module_keepalive_keeps_one_pump_per_port(monkeypatch):
    monkeypatch.setattr(FramePump, "keepalive", lambda self, seconds=None: None)
    frame_pump.keepalive(1, port=PORT_A)
    frame_pump.keepalive(1, port=PORT_B)
    frame_pump.keepalive(1, port=PORT_A)
    assert set(frame_pump._PUMPS) == {PORT_A, PORT_B}
    assert frame_pump.get_pump(PORT_A).port == PORT_A
    assert frame_pump.get_pump(PORT_A) is not frame_pump.get_pump(PORT_B)


def test_pid_lookup_is_cached_between_ticks(two_pobs):
    pump = FramePump(port=PORT_A)
    for _ in range(10):
        pump._tick()
    assert two_pobs["pid_lookups"] == 1  # not once per 50 ms tick
    assert two_pobs["posts"] == [HWND_A] * 10


def test_unknown_pid_falls_back_to_any_window(two_pobs):
    two_pobs["listeners"].clear()  # e.g. the TCP table lookup failed
    pump = FramePump(port=PORT_A)
    pump._tick()
    assert two_pobs["posts"] == [HWND_B]


def test_known_pid_without_window_posts_nothing(two_pobs):
    del two_pobs["windows"][PID_A]
    pump = FramePump(port=PORT_A)
    pump._tick()
    assert two_pobs["posts"] == []  # never drive the other instance instead


def test_dead_window_is_re_resolved(two_pobs):
    pump = FramePump(port=PORT_A)
    pump._tick()
    # PoB A restarted on the same port: new window, same PID.
    two_pobs["alive"].discard(HWND_A)
    two_pobs["alive"].add(0xA1)
    two_pobs["windows"][PID_A] = 0xA1
    pump._tick()
    assert two_pobs["posts"] == [HWND_A, 0xA1]


def test_pid_change_on_keepalive_is_picked_up(two_pobs):
    pump = FramePump(port=PORT_A)
    pump.enabled = False  # keep keepalive from starting a thread
    pump._tick()
    # A different PoB now owns port A, while the old window is still open.
    two_pobs["listeners"][PORT_A] = 3333
    two_pobs["windows"][3333] = 0xC0
    two_pobs["alive"].add(0xC0)
    pump._tick()  # no keepalive yet: the cached window stays
    pump._recheck = True  # what keepalive() sets
    pump._tick()
    assert two_pobs["posts"] == [HWND_A, HWND_A, 0xC0]


def test_off_windows_is_a_noop(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert frame_pump.pid_listening_on(PORT_A) is None
    assert frame_pump.find_pob_window(PID_A) is None
    frame_pump.keepalive(5, port=PORT_A)
    pump = frame_pump.get_pump(PORT_A)
    assert not pump.enabled and pump._thread is None


# --- TCP table parsing (pure Python, hand-built buffer) ---------------------


def _row(addr: str, port: int, pid: int, state: int = 2) -> bytes:
    # Address and port in network byte order; the port DWORD's upper half is 0.
    return (
        struct.pack("<I", state)
        + socket.inet_aton(addr)
        + struct.pack(">H", port)
        + b"\x00\x00"
        + b"\x00" * 8  # remote addr + port (0 for listeners)
        + struct.pack("<I", pid)
    )


def _table(*rows: bytes) -> bytes:
    return struct.pack("<I", len(rows)) + b"".join(rows)


def test_parse_tcp_table_reads_network_byte_order():
    buf = _table(_row("127.0.0.1", 49085, 1111), _row("0.0.0.0", 445, 4))
    rows = frame_pump.parse_tcp_owner_pid_table(buf)
    # 49085 is 0xBFBD; read little-endian it would come out as 48575.
    assert rows == [("127.0.0.1", 49085, 1111), ("0.0.0.0", 445, 4)]


def test_parse_tcp_table_ignores_truncated_rows():
    buf = _table(_row("127.0.0.1", 49085, 1111), _row("127.0.0.1", 49086, 2222))
    assert frame_pump.parse_tcp_owner_pid_table(buf[:-5]) == [("127.0.0.1", 49085, 1111)]
    assert frame_pump.parse_tcp_owner_pid_table(b"") == []


def test_pid_listening_on_prefers_exact_host(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    buf = _table(
        _row("0.0.0.0", 49085, 9999),
        _row("127.0.0.1", 49085, 1111),
        _row("0.0.0.0", 49086, 2222),
    )
    monkeypatch.setattr(frame_pump, "_listener_table", lambda: buf)
    assert frame_pump.pid_listening_on(49085) == 1111
    assert frame_pump.pid_listening_on(49086) == 2222  # wildcard listener
    assert frame_pump.pid_listening_on(49087) is None


def test_pid_listening_on_swallows_lookup_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")

    def boom():
        raise OSError("iphlpapi unavailable")

    monkeypatch.setattr(frame_pump, "_listener_table", boom)
    assert frame_pump.pid_listening_on(49085) is None


# --- find_pob_window PID filter, against a fake user32 ----------------------


@pytest.mark.skipif(sys.platform != "win32", reason="WINFUNCTYPE is Windows-only")
def test_find_pob_window_filters_by_pid(monkeypatch):
    import ctypes

    title = "Build - Path of Building (PoE2)"
    windows = [  # z-order: B's console, B's render, A's console, A's render
        (0xB1, PID_B, title, "SimpleGraphic Console Class"),
        (0xB0, PID_B, title, "GLFW30"),
        (0xA1, PID_A, title, "SimpleGraphic Console Class"),
        (0xA0, PID_A, title, "GLFW30"),
        (0xD0, PID_A, "Notepad", "Notepad"),
    ]
    by_hwnd = {w[0]: w for w in windows}

    class FakeUser32:
        @staticmethod
        def EnumWindows(proc, _lparam):
            for hwnd, *_ in windows:
                proc(hwnd, 0)
            return True

        @staticmethod
        def GetWindowThreadProcessId(hwnd, pid_ref):
            pid_ref._obj.value = by_hwnd[hwnd][1]
            return 1

        @staticmethod
        def GetWindowTextW(hwnd, buf, _n):
            buf.value = by_hwnd[hwnd][2]

        @staticmethod
        def GetClassNameW(hwnd, buf, _n):
            buf.value = by_hwnd[hwnd][3]

    class FakeWindll:
        user32 = FakeUser32()

    monkeypatch.setattr(ctypes, "windll", FakeWindll())
    assert frame_pump.find_pob_window(PID_A) == 0xA0
    assert frame_pump.find_pob_window(PID_B) == 0xB0
    assert frame_pump.find_pob_window() == 0xB0  # no pid: first in z-order
    assert frame_pump.find_pob_window(4242) is None
