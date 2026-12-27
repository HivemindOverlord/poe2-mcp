"""
A frozen Path of Building: its port accepts connections, but nothing answers.

Measured with a suspended PoB: the searches waited for the full timeout six times, 3 to
6 minutes, and every other PoB tool queued behind them. They now stop after 26 seconds.
"""

import asyncio
import json
import socketserver
import threading
import time

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import client as client_module
from src.pob import open_build
from src.pob.client import FROZEN, PoBClient, PoBConnectionError


class FreezingPoB:
    """A bridge on a real port. ``frozen`` holds the methods it does not answer."""

    def __init__(self):
        self.frozen = set()
        self.seen = []
        self.done = threading.Event()
        bridge = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                line = self.rfile.readline()
                if not line:
                    return
                method = json.loads(line)["method"]
                bridge.seen.append(method)
                if method in bridge.frozen or "all" in bridge.frozen:
                    bridge.done.wait(10)
                    return
                self.wfile.write(b'{"result": {"status": "ok", "build_name": "Mine"}}\n')

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.done.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def pob(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "FROZEN_CHECK_S", 0.2)
    monkeypatch.setattr(open_build, "SEARCH_DIR", tmp_path)
    bridge = FreezingPoB()
    yield bridge
    bridge.close()


def test_a_frozen_pob_is_waited_for_only_once(pob):
    client = PoBClient(port=pob.port, timeout=0.4)
    pob.frozen = {"all"}
    start = time.monotonic()
    for _ in range(5):
        with pytest.raises(PoBConnectionError, match="is frozen"):
            client.recalculate()
    assert time.monotonic() - start < 1.5
    assert pob.seen == ["recalculate", "ping"]


def test_one_slow_command_does_not_count_as_frozen(pob):
    client = PoBClient(port=pob.port, timeout=0.4)
    pob.frozen = {"recalculate"}
    with pytest.raises(PoBConnectionError, match="busy or frozen"):
        client.recalculate()
    assert client.get_build("xml")["status"] == "ok"


def test_the_client_works_again_once_a_ping_is_answered(pob):
    client = PoBClient(port=pob.port, timeout=0.4)
    pob.frozen = {"all"}
    with pytest.raises(PoBConnectionError):
        client.recalculate()
    pob.frozen = set()
    assert client.is_connected()
    client.recalculate()


def test_the_build_is_left_for_pob_to_load_when_it_recovers(pob):
    client = PoBClient(port=pob.port, timeout=0.4)
    with pytest.raises(open_build.BuildNotPutBack) as error:
        with open_build.KeptBuild(client, "<PathOfBuilding2/>", "Mine"):
            pob.frozen = {"all"}
            client.recalculate()
    assert pob.seen[-1] == "load_build"
    assert FROZEN in str(error.value) and "recovers without a restart" in str(error.value)


@pytest.mark.parametrize(
    "tool", ["pob_find_best_supports", "pob_attribute_damage", "pob_find_gear_upgrade"]
)
def test_a_search_says_that_pob_runs_but_does_not_answer(pob, tool):
    pob.frozen = {"all"}
    server = PoE2BuildOptimizerMCP()
    server._get_pob_client = lambda *args: PoBClient(port=pob.port, timeout=0.2)
    text = asyncio.run(server.handle_call_tool(tool, {"slot": "Belt"}))[0].text
    assert "is running but did not answer" in text and "Start PoB" not in text


def test_status_says_that_pob_runs_but_does_not_answer(pob, monkeypatch):
    from src.pob import installer

    monkeypatch.setattr(client_module, "FROZEN_CHECK_S", 5.0)  # longer than the status ping
    status = {
        "pob_installed": True,
        "files_present": True,
        "launch_patched": True,
        "bridge_reachable": False,
        "outdated_files": [],
        "bridge_port": pob.port,
    }
    monkeypatch.setattr(installer, "get_bridge_status", lambda *args, **options: status)
    pob.frozen = {"all"}
    server = PoE2BuildOptimizerMCP()
    text = asyncio.run(server.handle_call_tool("pob_status", {}))[0].text
    assert "is running but did not answer" in text
