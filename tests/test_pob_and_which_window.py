"""Several copies of Path of Building can be open: the tools must agree on one and name it."""

import asyncio
import base64
import json
import socketserver
import threading
import time
import zlib

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import installer
from src.pob.client import PoBClient


def share_code(build: str) -> str:
    xml = f'<PathOfBuilding2><Build level="90"/><Notes>{build}</Notes></PathOfBuilding2>'
    return base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()


class FakePoB:
    """Answers like the bridge add-on, with one build open."""

    def __init__(self, build: str, port: int = 0):
        pob = self
        self.build, self.frozen = build, False

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                request = json.loads(self.rfile.readline())
                if pob.frozen:
                    time.sleep(2)
                    return
                reply = {
                    "ping": {"status": "ok", "build_loaded": True, "build_name": pob.build},
                    "get_build": {"name": pob.build, "code": share_code(pob.build)},
                }.get(request["method"], {})
                self.wfile.write((json.dumps({"id": 1, "result": reply}) + "\n").encode())

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def two(monkeypatch):
    first, second = FakePoB("Bow"), FakePoB("Mace")
    monkeypatch.setattr(PoBClient, "BRIDGE_PORTS", (first.port, second.port))
    monkeypatch.setattr(PoBClient, "HEADLESS_PORT", 1)
    monkeypatch.setattr(installer, "find_pob_installation", lambda: None)
    yield first, second
    for pob in (first, second):
        pob.close()


@pytest.fixture
def ask():
    server = PoE2BuildOptimizerMCP()

    def call(tool: str, **args) -> str:
        return asyncio.run(server.handle_call_tool(tool, args))[0].text

    return call


def test_the_reply_names_the_window_when_two_are_open(two, ask):
    reply = ask("pob_get_build")
    assert share_code("Bow") in reply
    assert "more than one Path of Building is open" in reply
    assert f"Also open: port {two[1].port} ('Mace')" in reply
    assert "more than one" not in ask("pob_get_build")  # said once


def test_status_describes_the_window_the_tools_use(two, ask, monkeypatch):
    first, second = two
    monkeypatch.setattr(PoBClient, "BRIDGE_PORTS", (second.port,))
    assert share_code("Mace") in ask("pob_get_build")
    monkeypatch.setattr(PoBClient, "BRIDGE_PORTS", (first.port, second.port))
    status = ask("pob_status")
    assert f"Bridge reachable (port {second.port}): True" in status
    assert f"Also open: port {first.port} ('Bow')" in status


def test_a_closed_window_is_not_swapped_silently(two, ask):
    first, second = two
    ask("pob_get_build")
    first.close()
    reply = ask("pob_get_build")
    assert share_code("Mace") in reply
    assert f"used before (port {first.port}) is closed" in reply
    assert f"port {second.port} ('Mace')" in reply


def test_a_frozen_window_is_not_swapped(two, ask):
    ask("pob_get_build")
    two[0].frozen = True
    reply = ask("pob_get_build")
    assert share_code("Mace") not in reply and "is running but" in reply
    assert "Also open" in ask("pob_status")


def test_the_player_can_choose_the_window(two, ask):
    assert f"now use the Path of Building on port {two[1].port}" in ask(
        "pob_status", port=two[1].port
    )
    assert share_code("Mace") in ask("pob_get_build")
    two[0].close()
    assert "nothing was switched" in ask("pob_status", port=two[0].port)
    assert share_code("Mace") in ask("pob_get_build")


def test_the_windowless_copy_is_found(two, ask, monkeypatch):
    monkeypatch.setattr(PoBClient, "BRIDGE_PORTS", (1,))
    monkeypatch.setattr(PoBClient, "HEADLESS_PORT", two[1].port)
    assert f"Bridge reachable (port {two[1].port}): True" in ask("pob_status")
    assert share_code("Mace") in ask("pob_get_build")


def test_no_default_port_that_a_client_could_fill_in():
    server = PoE2BuildOptimizerMCP()
    options = asyncio.run(server._options_of("pob_status"))
    assert "default" not in options["port"]
