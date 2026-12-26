"""Simultaneous calls get the same answers as calls made one at a time.

Clients send tool calls in parallel. On a fresh server, one of two parallel
find_stat_sources calls used to search a half-built index and answer "no match".
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import src.data.stat_source_index as stat_source_index
from src.data.game_constants import GameConstants
from src.data.keyword_definitions import KeywordDefinitions
from src.data.stat_source_index import StatSourceIndex
from src.mcp_server import PoE2BuildOptimizerMCP

THREADS = 6


def _found_nothing(sources):
    return not any(sources[k] for k in ("skills", "mods", "passive_nodes", "ascendancy_nodes"))


@pytest.mark.parametrize(
    "make,build_step,use",
    [
        (
            StatSourceIndex,
            "_build_skill_index",
            lambda index: not _found_nothing(index.find_sources("chance to shock")),
        ),
        (GameConstants, "_read_file", lambda constants: constants.available),
        (KeywordDefinitions, "_read_file", lambda keywords: keywords.find("ignite") is not None),
    ],
    ids=["stat_source_index", "game_constants", "keyword_definitions"],
)
def test_first_use_from_many_threads_sees_complete_data(monkeypatch, make, build_step, use):
    builds = []
    original = getattr(make, build_step)

    def slow_build(self):
        builds.append(1)
        time.sleep(0.2)  # hold the race window open
        return original(self)

    monkeypatch.setattr(make, build_step, slow_build)
    loader = make()
    start = threading.Barrier(THREADS)

    def worker(_):
        start.wait()
        return use(loader)

    with ThreadPoolExecutor(THREADS) as pool:
        assert all(pool.map(worker, range(THREADS)))
    assert len(builds) == 1


CALLS = [
    ("find_stat_sources", {"query": "chance to shock"}),
    ("find_stat_sources", {"query": "maximum life"}),
    ("find_best_supports", {"skill_name": "Fireball"}),
    ("find_best_supports", {"skill_name": "Arc"}),
    ("calculate_character_dps", {"spell_name": "Fireball"}),
    ("explain_mechanic", {"mechanic_name": "ignite"}),
    ("inspect_spell_gem", {"spell_name": "Arc"}),
    ("list_all_spells", {"filter_element": "cold"}),
    ("list_all_notables", {"filter_stat": "fire"}),
    ("search_mods_by_stat", {"stat_keyword": "fire resistance"}),
]


def test_parallel_answers_match_serial_answers(monkeypatch):
    async def run():
        server = PoE2BuildOptimizerMCP()
        await server.initialize()

        async def call(tool, arguments):
            return (await server.handle_call_tool(tool, arguments))[0].text

        try:
            monkeypatch.setattr(stat_source_index, "_INSTANCE", None)  # as on a fresh server
            parallel = await asyncio.gather(*(call(*c) for c in CALLS * 2))
            serial = [await call(*c) for c in CALLS]
        finally:
            await server.cleanup()
        return parallel, serial * 2

    parallel, serial = asyncio.run(run())
    different = [c for c, p, s in zip(CALLS * 2, parallel, serial) if p != s]
    assert not different
