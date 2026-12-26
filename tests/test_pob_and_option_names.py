"""Every option does what it says, and one a tool lacks is never ignored silently."""

from __future__ import annotations

import json
import re
from pathlib import Path

import mcp.types as types
import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.utils.list_filters import damage_elements, has_any_tag, words_match
from src.utils.option_names import rename_options, unused_options

GAME = Path(__file__).parent.parent / "data" / "game"
needs_data = pytest.mark.skipif(
    not (GAME / "skill_gems" / "skill_gems.json").exists(), reason="needs the game data"
)


@pytest.fixture(scope="module")
def server():
    from src.parsers.passive_tree_resolver import PassiveTreeResolver

    made = PoE2BuildOptimizerMCP()
    made.passive_tree_resolver = PassiveTreeResolver()
    return made


async def _ask(server, tool, **arguments) -> str:
    return (await server.handle_call_tool(tool, arguments))[0].text


def _total(text: str) -> int:
    """The number of results a list tool reports."""
    head = "\n".join(text.splitlines()[:4])
    found = re.search(r"of (\d+)\)|\((\d+) match|(\d+) total|Found:\*\* (\d+)", head)
    return int(next(g for g in found.groups() if g))


def test_words_match_in_any_order_but_only_from_the_start_of_a_word():
    assert words_match("resistance cold", "base_cold_damage_resistance_%")
    assert words_match("fire damage", "20% increased Fire Damage")
    assert not words_match("to fire", "converted fire")


def test_tags_and_elements():
    assert has_any_tag(["Area", "Spell"], ["aoe"])
    assert not has_any_tag(["Spell"], ["fire"])
    assert damage_elements(["Spell", "Cold"], ["physical"]) == ["Physical", "Cold"]
    assert damage_elements(["Attack"], []) == ["Physical"]
    assert damage_elements(["Buff"], []) == []


def test_an_option_is_renamed_only_when_type_and_place_fit():
    options = {"filter_tags": {"type": "array"}, "filter_type": {"type": "string"}}
    assert rename_options("t", {"tags": "fire"}, options) == {"filter_tags": ["fire"]}
    assert rename_options("t", {"item_class": "Boots"}, options) == {"filter_type": "Boots"}
    taken = {"item_class": "Boots", "filter_type": "Ring"}
    assert rename_options("t", taken, options) == taken
    assert rename_options("t", {"item_class": 5}, options) == {"item_class": 5}
    assert len(unused_options("t", taken, options)) == 1


@needs_data
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool, typed, proper",
    [
        ("list_all_spells", {"element": "fire"}, {"filter_element": "fire"}),
        ("list_all_supports", {"tags": ["fire"]}, {"filter_tags": ["fire"]}),
        ("list_all_uniques", {"item_class": "helmet"}, {"slot": "helmet"}),
        ("list_all_notables", {"stat": "life"}, {"filter_stat": "life"}),
        ("list_all_base_items", {"filter_class": "Boots"}, {"filter_type": "Boots"}),
        (
            "get_mod_tiers",
            {"mod_base": "maximum life", "item_class": "Boots"},
            {"mod_base": "maximum life", "item_type": "Boots"},
        ),
        (
            "search_items",
            {"query": "shield", "item_class": "Tower Shield"},
            {"query": "shield", "filters": {"item_class": "Tower Shield"}},
        ),
    ],
)
async def test_another_tools_word_for_an_option_works(server, tool, typed, proper):
    assert await _ask(server, tool, **typed) == await _ask(server, tool, **proper)


@needs_data
@pytest.mark.asyncio
async def test_an_unknown_option_is_named_first(server):
    text = await _ask(
        server, "calculate_character_dps", spell_name="Fireball", increased_damage=100
    )
    assert text.startswith("> **Not used**: `increased_damage`")
    assert "`increased_spell_damage`" in text.splitlines()[0]
    text = await _ask(
        server, "calculate_character_dps", spell_name="Fireball", enemy={"fire_resistence": 50}
    )
    assert "`fire_resistance`" in text.splitlines()[0]
    text = await _ask(
        server, "find_best_supports", skill_name="Fireball", enemy_resistance={"fir": 50}
    )
    assert "`fir`" in json.loads(text)["options_not_used"][0]


@needs_data
@pytest.mark.asyncio
async def test_a_real_client_gets_the_note_too(server):
    call = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name="list_all_notables", arguments={"filter": "x"}),
    )
    result = (await server.server.request_handlers[types.CallToolRequest](call)).root
    assert result.content[0].text.startswith("> **Not used**: `filter`")


@needs_data
@pytest.mark.asyncio
async def test_a_damage_range_gets_a_plain_error(server):
    text = await _ask(
        server, "calculate_character_dps", spell_name="Fireball", added_damage={"fire": [5, 9]}
    )
    assert text.startswith("Error: added_damage.fire must be one number")


@needs_data
@pytest.mark.asyncio
async def test_unique_slots_take_the_games_own_names(server):
    async def count(slot):
        return _total(await _ask(server, "list_all_uniques", slot=slot))

    assert await count("Body Armour") == await count("body") > 0
    assert await count("Helmets") == await count("helmet") > 0
    assert 0 < await count("Two Handed Mace") < await count("mace") < await count("weapon")
    assert "Use weapon" in await _ask(server, "list_all_uniques", slot="zzz")


@needs_data
@pytest.mark.asyncio
async def test_mods_are_found_by_the_words_on_the_item(server):
    text = await _ask(server, "list_all_mods", filter_stat="cold resistance", limit=3)
    assert _total(text) > 0
    assert "Cold Resistance" in text


@needs_data
@pytest.mark.asyncio
async def test_the_physical_filter_leaves_out_skills_without_damage(server):
    text = await _ask(server, "list_all_spells", filter_element="physical", limit=200)
    assert "**Animus Exchange**" not in text
    assert all("Physical" in line for line in re.findall(r"^\*\*.+\*\* \((.+)\)$", text, re.M))


@needs_data
@pytest.mark.asyncio
async def test_rare_items_are_equipment(server):
    text = await _ask(server, "search_items", query="shield", filters={"rarity": "rare"})
    assert "Skill Gems" not in text


@needs_data
@pytest.mark.asyncio
async def test_a_given_item_level_rules_out_higher_mods(server):
    ask = dict(mod_ids=["IncreasedLife8"], base_type="Boots")
    assert "**Valid:** NO" in await _ask(server, "validate_item_mods", item_level=1, **ask)
    assert "**Valid:** YES" in await _ask(server, "validate_item_mods", item_level=60, **ask)
