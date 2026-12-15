"""
Frame pump that keeps PoB's OnFrame (and so the bridge) running in the background.

No live PoB needed: the window lookup is stubbed, so the pump thread runs but
posts nothing.
"""

import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pob import frame_pump
from src.pob.frame_pump import FramePump


def test_disabled_pump_is_a_noop():
    pump = FramePump()
    pump.enabled = False
    pump.keepalive(5)
    assert pump._thread is None
    assert pump._deadline == 0.0


@pytest.mark.skipif(sys.platform != "win32", reason="pump only runs on Windows")
def test_keepalive_extends_deadline_and_reuses_thread(monkeypatch):
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda: None)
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
    monkeypatch.setattr(frame_pump, "find_pob_window", lambda: None)
    pump = FramePump(linger_s=0.05, interval_s=0.01)
    pump.keepalive()
    time.sleep(0.3)
    assert pump._deadline <= time.monotonic()
    assert not pump._wake.is_set()  # parked waiting for the next keepalive


def test_client_send_triggers_keepalive(monkeypatch):
    from src.pob.client import PoBClient, PoBConnectionError

    calls = []
    monkeypatch.setattr(frame_pump, "keepalive", lambda seconds=None: calls.append(seconds))
    client = PoBClient(port=1, timeout=0.2)  # nothing listens on port 1
    with pytest.raises(PoBConnectionError):
        client.ping()
    assert calls and calls[0] >= 0.2
