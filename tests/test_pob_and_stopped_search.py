"""
A cancelled search (Esc, or the app was closed) ends at its next command and puts the build back.

Measured with a real Path of Building: a cancelled support search went on for 207 s and every
other PoB tool waited for it. When the app was closed, PoB kept the half-changed build.
"""

import asyncio
import threading

import pytest

from src.pob import open_build
from src.pob.client import PoBClient, SearchStopped
from src.pob.open_build import KeptBuild
from src.utils.pob_turns import STOP, PoBTurns, SharedLock


class Client(PoBClient):
    """The real client with PoB's side replaced: ``build`` is what is open in PoB."""

    def __init__(self):
        super().__init__(port=1)
        self.build, self.commands, self.busy = "player's build", 0, threading.Event()

    def _send_command(self, method, params=None):
        if self.stop is not None and self.stop.is_set():
            return super()._send_command(method, params)  # raises before it connects
        self.commands += 1
        self.build = (params or {}).get("xml", self.build)
        if self.commands >= 3:
            self.busy.set()
        return {}


def _search(client, restore=True):
    """Like the real searches: a failing candidate is noted and the next one is tried."""
    with KeptBuild(client, "player's build" if restore else None, "Mine"):
        for number in range(2000):
            try:
                client.load_build(xml=f"candidate {number}", name="search")
            except Exception:  # noqa: BLE001 - what the searches do
                pass
            threading.Event().wait(0.005)


@pytest.fixture
def turns(tmp_path, monkeypatch):
    monkeypatch.setattr(open_build, "SEARCH_DIR", tmp_path / "copies")
    return PoBTurns(SharedLock(tmp_path / "lock"))


async def _cancel_a_search(turns, client, restore=True):
    async def handler():
        await asyncio.to_thread(_search, client, restore)

    call = asyncio.create_task(turns.run("pob_find_best_supports", handler))
    await asyncio.to_thread(client.busy.wait, 5)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    async def read():
        return client.build

    return await asyncio.wait_for(turns.run("pob_get_build", read), 3)


def test_a_cancelled_search_stops_and_puts_the_build_back(turns, tmp_path):
    client = Client()
    assert asyncio.run(_cancel_a_search(turns, client)) == "player's build"
    assert client.commands < 100
    assert list((tmp_path / "copies").glob("*.xml")) == []
    assert client.stop is None


def test_a_search_that_does_not_restore_also_stops(turns):
    client = Client()
    assert asyncio.run(_cancel_a_search(turns, client, restore=False)).startswith("candidate")
    assert client.commands < 100


def test_the_next_search_is_not_stopped(turns):
    client = Client()

    async def scenario():
        await _cancel_a_search(turns, client)

        async def handler():
            with KeptBuild(client, "player's build", "Mine"):
                return client.load_build(xml="candidate", name="search")

        return await turns.run("pob_find_best_supports", handler)

    assert asyncio.run(scenario()) == {}
    assert STOP.get() is None


def test_a_stopped_client_sends_nothing(monkeypatch):
    client = PoBClient(port=1)
    client.stop = threading.Event()
    client.stop.set()
    monkeypatch.setattr("src.pob.client.socket.socket", lambda *a: pytest.fail("connected"))
    with pytest.raises(SearchStopped):
        client.ping()


def test_other_tools_are_not_stopped_halfway(turns):
    """Loading a build is a few quick commands; cancelled in between, it still finishes."""
    client = Client()

    def load():
        for step in range(6):
            client.load_build(xml=f"step {step}", name="load")
            threading.Event().wait(0.01)

    async def scenario():
        call = asyncio.create_task(turns.run("pob_load_build", lambda: asyncio.to_thread(load)))
        await asyncio.to_thread(client.busy.wait, 5)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

        async def read():
            return client.build

        return await turns.run("pob_get_build", read)

    assert asyncio.run(scenario()) == "step 5"
