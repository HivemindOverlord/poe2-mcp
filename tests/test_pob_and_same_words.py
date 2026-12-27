"""
Every search tool understands the same words.

"armor" found no notable and 2 of 672 mods, "aoe" nothing on the tree, and "cold penetration"
got a list of stat ids instead of an explanation. Only find_stat_sources knew that players
and the game word things differently.
"""

import re

import pytest
import pytest_asyncio

from src import mcp_server
from src.stat_text_match import pick, says, spell_out

SEARCHES = {
    "list_all_notables": "filter_stat",
    "list_all_keystones": "filter_stat",
    "list_all_mods": "filter_stat",
    "search_mods_by_stat": "stat_keyword",
}
SAME = [
    ("armor", "armour"),
    ("aoe", "area of effect"),
    ("crit chance", "critical chance"),
    ("life regen", "life regeneration"),
    ("fire res", "fire resistance"),
]


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def server():
    server = mcp_server.PoE2BuildOptimizerMCP()
    await server.initialize()
    yield server
    await server.cleanup()


pytestmark = pytest.mark.asyncio(loop_scope="module")


async def call(server, name, **arguments):
    return (await server.handle_call_tool(name, arguments))[0].text


def names(text):
    return re.findall(r"^#{2,3} (?!Results)(.+)|^- \*\*(.+?)\*\*", text, re.M)


@pytest.mark.parametrize("tool", SEARCHES)
@pytest.mark.parametrize("short,full", SAME)
async def test_short_forms_find_the_same(server, tool, short, full):
    short_reply = await call(server, tool, **{SEARCHES[tool]: short, "limit": 10})
    full_reply = await call(server, tool, **{SEARCHES[tool]: full, "limit": 10})
    assert names(short_reply) == names(full_reply)
    if tool != "list_all_keystones":
        assert names(short_reply)


async def test_word_forms_and_order(server):
    text = await call(server, "list_all_notables", filter_stat="cold penetration")
    assert "Penetrates" in text and "Cold Resistance" in text


async def test_increased_is_dropped_only_when_nothing_has_it(server):
    text = await call(server, "search_mods_by_stat", stat_keyword="increased cold resistance")
    assert (
        "to Cold Resistance" in text.split("- Type")[0] and "without the word 'increased'" in text
    )
    more = await call(server, "search_mods_by_stat", stat_keyword="more damage")
    assert "without the word" not in more
    notables = await call(server, "list_all_notables", filter_stat="increased cold resistance")
    assert "Searched without 'increased'" in notables
    exact = await call(server, "list_all_notables", filter_stat="increased attack speed")
    assert "Searched without" not in exact


async def test_both_mod_lists_agree(server):
    listed = await call(server, "list_all_mods", filter_stat="increased cold resistance")
    searched = await call(server, "search_mods_by_stat", stat_keyword="increased cold resistance")
    total = int(re.search(r"\(\d+ of (\d+)\)", listed)[1])
    assert total == int(re.search(r"Found:\*\* (\d+)", searched)[1]) > 10


async def test_the_stat_itself_comes_before_mods_that_mention_it(server):
    text = await call(server, "search_mods_by_stat", stat_keyword="maximum life", limit=3)
    lines = re.findall(r"- Text: (.+)", text)
    assert len(lines) == 3 and all("to maximum Life" in line for line in lines)


async def test_tiers_take_the_same_words(server):
    armor = await call(server, "get_mod_tiers", mod_base="armor", item_type="gloves")
    assert "to Armour" in armor
    cold = await call(
        server, "get_mod_tiers", mod_base="increased cold resistance", item_type="gloves"
    )
    assert "## ColdResist" in cold


async def test_item_search_finds_uniques_by_their_mods(server):
    text = await call(server, "search_items", query="attack speed")
    assert text.startswith("No item is called 'attack speed'.")
    assert "increased Attack Speed" in text and "find_stat_sources" in text
    by_name = await call(server, "search_items", query="Ruby Ring")
    assert by_name.startswith("Found") and "**Ruby Ring**" in by_name
    assert "No items found" in await call(server, "search_items", query="zzqx vorpal")


@pytest.mark.parametrize(
    "search,definition",
    [
        ("cold penetration", "Resistance Penetration"),
        ("crit chance", "Critical Hits"),
        ("chance to shock", "Shock is an Ailment"),
        ("minion damage", "Minions are"),
    ],
)
async def test_searches_explain_the_terms_in_them(server, search, definition):
    text = await call(server, "explain_mechanic", mechanic_name=search)
    assert definition in text.split("# Suggestions")[0].split("# Lexical")[0]


async def test_short_form_of_a_known_mechanic(server):
    text = await call(server, "explain_mechanic", mechanic_name="life regen")
    assert "LIFE REGENERATION" in text


async def test_stat_ids_are_left_alone(server):
    text = await call(server, "list_all_mods", filter_stat="base_maximum_life", limit=2)
    assert "to maximum Life" in text
    assert spell_out("base_res_%") == "base_res_%"


async def test_matching_rules():
    assert says("cold pen", "Damage Penetrates 6% Cold Resistance")
    assert not says("", "anything") and not says("the of", "anything")
    assert pick("more fire", ["+5% to Fire Resistance"], lambda line: [line])[1]
    assert pick("fire", ["Cold"], lambda line: [line]) == ([], "")
