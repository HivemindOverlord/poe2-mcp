"""PoB closed or busy, and no internet: the server stays responsive and says
what it could not find out."""

import asyncio
import socket
import threading
import time

import pytest

from src.data import data_distributor, update_manager
from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob.client import PoBClient, PoBConnectionError

POB_TOOLS = {
    "pob_get_passive_tree": {},
    "pob_get_build": {},
    "pob_get_calcs": {},
    "pob_load_build": {"xml": "<PathOfBuilding2><Build/></PathOfBuilding2>"},
    "pob_attribute_damage": {},
    "pob_find_gear_upgrade": {"slot": "Helmet"},
    "pob_find_best_supports": {},
}


@pytest.fixture
def closed_ports():
    """Four ports nothing listens on."""
    held = [socket.socket() for _ in range(4)]
    for sock in held:
        sock.bind(("127.0.0.1", 0))
    ports = tuple(sock.getsockname()[1] for sock in held)
    for sock in held:
        sock.close()
    return ports


@pytest.fixture
def busy_pob():
    """A port that accepts and never answers, like PoB during a long calculation."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    yield server.getsockname()[1]
    server.close()


def test_closed_pob_is_noticed_quickly(closed_ports):
    start = time.monotonic()
    assert PoBClient.find_bridge(ports=closed_ports) is None
    assert time.monotonic() - start < 1.5  # was about 2 s for each port on Windows


def test_closed_pob_error_is_plain(closed_ports):
    with pytest.raises(PoBConnectionError, match="does not answer on port") as error:
        PoBClient(port=closed_ports[0]).get_calcs()
    assert "WinError" not in str(error.value) and "Errno" not in str(error.value)


def test_busy_pob_keeps_its_full_timeout(busy_pob):
    start = time.monotonic()
    with pytest.raises(PoBConnectionError, match="did not answer within 1.2 s"):
        PoBClient(port=busy_pob, timeout=1.2).get_calcs()
    assert time.monotonic() - start >= 1.1


@pytest.mark.parametrize("tool", sorted(POB_TOOLS))
async def test_looking_for_pob_does_not_block_other_requests(monkeypatch, tool):
    server = PoE2BuildOptimizerMCP()
    release = threading.Event()

    def slow_search(**kwargs):
        release.wait(5)
        return None

    monkeypatch.setattr(PoBClient, "find_bridge", slow_search)
    monkeypatch.setattr(PoBClient, "is_connected", lambda self: False)
    call = asyncio.create_task(server.handle_call_tool(tool, POB_TOOLS[tool]))
    start = time.monotonic()
    await asyncio.sleep(0.1)
    waited = time.monotonic() - start
    release.set()
    await call
    assert waited < 2


@pytest.fixture
def offline(monkeypatch):
    """GitHub can't be reached; a packaged install, as from the .mcpb."""
    monkeypatch.delenv("POE2_MCP_NO_DATA_FETCH", raising=False)
    monkeypatch.delenv("POE2_MCP_NO_CODE_CHECK", raising=False)
    requests = []
    monkeypatch.setattr(data_distributor, "get_latest_release_info", lambda: requests.append(1))
    monkeypatch.setattr(update_manager, "_latest_code_release", lambda: None)
    monkeypatch.setattr(update_manager, "detect_install_kind", lambda: "packaged")
    return requests


async def test_update_check_offline_does_not_claim_to_be_current(offline):
    text = (await PoE2BuildOptimizerMCP().handle_call_tool("check_for_updates", {}))[0].text
    assert "**Update available:** unknown" in text
    assert "not checked: game data and server code" in text
    assert "Everything is current" not in text
    assert text.count("could not get the release list from GitHub") == 2
    assert len(offline) == 1  # one wait for the network, not two


def test_update_check_online_still_says_current(offline, monkeypatch):
    release = {"tag_name": "data-v1.0.0-2"}
    monkeypatch.setattr(data_distributor, "get_latest_release_info", lambda: release)
    monkeypatch.setattr(
        data_distributor, "get_local_data_version", lambda: {"release_tag": "data-v1.0.0-2"}
    )
    data = update_manager.get_data_status()
    assert data["checked"] and not data["update_available"]
    code = {"update_available": False, "checked": True}
    assert update_manager._recommend(data, code) == "Everything is current."


def test_startup_offline_does_not_claim_nothing_was_published(offline, monkeypatch):
    for local in (None, {"release_tag": "data-v1.0.0-2"}):
        monkeypatch.setattr(data_distributor, "get_local_data_version", lambda: local)
        update, reason = data_distributor.needs_update()
        assert not update
        assert "could not get the release list from GitHub" in reason
