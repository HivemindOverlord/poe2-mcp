"""List and search replies: true totals, every result reachable, and never
larger than an MCP client will show."""

import re

import pytest
import pytest_asyncio

from src.data.stat_source_index import get_stat_source_index
from src.mcp_server import PoE2BuildOptimizerMCP
from src.utils.tool_arguments import MAX_REPLY_CHARS, PAGED_TOOLS

BROADEST = {
    "find_stat_sources": {"query": "damage"},
    "get_available_mods": {"generation_type": "SUFFIX"},
    "search_mods_by_stat": {"stat_keyword": "damage"},
}
TOTAL = re.compile(
    r"\(\d+ of (\d+)\)|shown, (\d+) total|\((\d+) matches\)"
    r"|\*\*Found:\*\* (\d+)|\*\*Total families:\*\* (\d+)"
)


@pytest_asyncio.fixture
async def call():
    server = PoE2BuildOptimizerMCP()
    await server.initialize()

    async def run(name: str, **arguments) -> str:
        return (await server.handle_call_tool(name, arguments))[0].text

    yield run
    await server.cleanup()


async def test_paged_tools_lists_every_tool_with_a_limit():
    from mcp import types

    server = PoE2BuildOptimizerMCP()
    listed = await server.server.request_handlers[types.ListToolsRequest](
        types.ListToolsRequest(method="tools/list")
    )
    # search_trade_items shows 40 items at most, and a retry would search the site again.
    not_paged = {"report_error", "search_trade_items"}
    with_limit = {
        t.name: t.inputSchema["properties"]["limit"].get("default")
        for t in listed.root.tools
        if "limit" in t.inputSchema.get("properties", {}) and t.name not in not_paged
    }
    assert set(with_limit) == set(PAGED_TOOLS)
    for name, default in with_limit.items():
        assert default in (None, PAGED_TOOLS[name])


@pytest.mark.parametrize("name", sorted(PAGED_TOOLS))
async def test_largest_reply_fits_a_client(call, name):
    text = await call(name, limit=100_000, **BROADEST.get(name, {}))
    assert 200 < len(text) <= MAX_REPLY_CHARS


@pytest.mark.parametrize(
    "name", sorted(set(PAGED_TOOLS) - {"find_stat_sources", "list_all_keystones"})
)
async def test_following_the_offset_hint_reaches_everything(call, name):
    """Walk the pages as an AI would, using only what each reply says."""
    arguments = {**BROADEST.get(name, {}), "limit": 500}
    if name == "list_all_mods":
        arguments["filter_stat"] = "damage"
    entry = re.compile(r"^(?:### |- \*\*|\*\*(?=.*\*\* \())(.+)$", re.M)
    seen, offset = [], 0
    for _ in range(60):
        text = await call(name, offset=offset, **arguments)
        total = int(next(filter(None, TOTAL.search(text).groups())))
        seen += entry.findall(text)
        hint = re.search(r"Use offset=(\d+)", text)
        if not hint:
            break
        assert int(hint.group(1)) > offset
        offset = int(hint.group(1))
    else:
        pytest.fail("the pages never end")
    assert len(seen) == total > 0


async def test_stat_source_counts_are_the_real_ones(call):
    index = get_stat_source_index()
    everything = index.find_sources("damage", 10**6)
    text = await call("find_stat_sources", query="damage")
    for heading, category in (
        ("Skills", "skills"),
        ("Passive tree nodes", "passive_nodes"),
        ("Ascendancy notables", "ascendancy_nodes"),
        ("Item mods", "mods"),
    ):
        assert f"## {heading} (15 of {len(everything[category])}" in text
    area = len(index.skills_granting_stat("is_area_damage"))
    assert area > 100
    assert f"(+{area - 10} more)" in text
    assert "Not everything is shown" in text


async def test_complete_stat_source_reply_says_nothing_is_missing(call):
    text = await call("find_stat_sources", query="withered_on_hit")
    assert " of " not in "".join(re.findall(r"^## .*$", text, re.M))
    assert "Not everything is shown" not in text


@pytest.mark.parametrize("name", ["search_mods_by_stat", "get_available_mods"])
async def test_offset_past_the_end_says_so(call, name):
    text = await call(name, offset=90_000, **BROADEST[name])
    assert "is past the last one" in text
    assert "No mods found" not in text


async def test_list_all_mods_shows_what_a_mod_does(call):
    text = await call("list_all_mods", filter_stat="Strength1", generation_type="SUFFIX")
    assert re.search(r"### Strength1\b.*\n- Text: .*to Strength", text)


async def test_base_items_have_no_empty_heading(call):
    assert not re.search(r"^##\s*$", await call("list_all_base_items"), re.M)
