"""
Parallel calls to the tools that use the open Path of Building.

Measured with headless PoB and real builds: a build loaded during a support
search was reported as loaded and then overwritten when the search put the old
build back, and pob_get_build returned a half-changed build.
"""

import asyncio
import threading

import pytest
from mcp import types

from src.mcp_server import PoE2BuildOptimizerMCP


class OpenBuild:
    """Stands in for PoB: a search changes the build, then puts it back."""

    def __init__(self):
        self.build = "A"
        self.searching = threading.Event()
        self.finish = threading.Event()

    def search(self):
        before = self.build
        self.build = "candidate"
        self.searching.set()
        self.finish.wait(5)
        self.build = before
        return "searched"

    def load(self, build):
        self.build = build
        return f"loaded {build}"


@pytest.fixture
def server(monkeypatch):
    server = PoE2BuildOptimizerMCP()
    server.pob = OpenBuild()

    async def dispatch(name, arguments):
        work = {
            "pob_find_best_supports": server.pob.search,
            "pob_load_build": lambda: server.pob.load(arguments.get("xml")),
            "pob_get_build": lambda: server.pob.build,
            "pob_status": lambda: server.pob_turns.describe() or "idle",
            "get_formula": lambda: "formula",
        }[name]
        text = await asyncio.to_thread(work)
        return [types.TextContent(type="text", text=text)]

    monkeypatch.setattr(server, "_dispatch_tool", dispatch)
    return server


async def _call(server, name, **arguments):
    return (await server.handle_call_tool(name, arguments))[0].text


async def _start_search(server):
    search = asyncio.create_task(_call(server, "pob_find_best_supports"))
    assert await asyncio.to_thread(server.pob.searching.wait, 5)
    return search


def test_a_build_loaded_during_a_search_stays_open(server):
    async def scenario():
        search = await _start_search(server)
        load = asyncio.create_task(_call(server, "pob_load_build", xml="B"))
        read = asyncio.create_task(_call(server, "pob_get_build", format="xml"))
        await asyncio.sleep(0.05)
        assert not load.done() and not read.done()
        server.pob.finish.set()
        return await asyncio.gather(search, load, read)

    assert asyncio.run(scenario()) == ["searched", "loaded B", "B"]
    assert server.pob.build == "B"


def test_other_tools_do_not_wait(server):
    async def scenario():
        search = await _start_search(server)
        status = await asyncio.wait_for(_call(server, "pob_status"), 3)
        formula = await asyncio.wait_for(_call(server, "get_formula", formula_type="dps"), 3)
        server.pob.finish.set()
        await search
        return status, formula, await _call(server, "pob_status")

    status, formula, after = asyncio.run(scenario())
    assert "pob_find_best_supports has been running" in status
    assert formula == "formula" and after == "idle"


def test_cancelled_search_keeps_its_turn_until_the_build_is_back(server):
    async def scenario():
        search = await _start_search(server)
        search.cancel()
        with pytest.raises(asyncio.CancelledError):
            await search
        read = asyncio.create_task(_call(server, "pob_get_build", format="xml"))
        await asyncio.sleep(0.05)
        assert not read.done()
        server.pob.finish.set()
        return await read

    assert asyncio.run(scenario()) == "A"


def test_call_cancelled_while_waiting_never_runs(server):
    async def scenario():
        search = await _start_search(server)
        load = asyncio.create_task(_call(server, "pob_load_build", xml="B"))
        await asyncio.sleep(0.05)
        load.cancel()
        server.pob.finish.set()
        await search
        return await _call(server, "pob_get_build", format="xml")

    assert asyncio.run(scenario()) == "A"


def test_a_long_wait_is_explained(server):
    async def scenario():
        search = await _start_search(server)
        read = asyncio.create_task(_call(server, "pob_get_build", format="xml"))
        await asyncio.sleep(1.1)
        server.pob.finish.set()
        await search
        return await read

    text = asyncio.run(scenario())
    assert text.startswith("> Waited 1 s: Path of Building was busy with `pob_find_best_supports`")
    assert text.endswith("A")


def test_a_failing_tool_gives_its_turn_back(server):
    async def broken():
        raise RuntimeError("broken")

    async def scenario():
        with pytest.raises(RuntimeError):
            await server.pob_turns.run("pob_get_calcs", broken)
        return await asyncio.wait_for(_call(server, "pob_get_build", format="xml"), 3)

    assert asyncio.run(scenario()) == "A"
