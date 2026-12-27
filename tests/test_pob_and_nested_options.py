"""Options that are objects: every key counts, and a wrong key or value is named."""

import re
from pathlib import Path

import mcp.types as types
import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.utils.option_names import rename_options, unused_options
from src.utils.value_checks import unknown_tags_note, wrong_dps_value, wrong_tolerance

DATA = Path(__file__).parent.parent / "data" / "game" / "skill_gems" / "skill_gems.json"
needs_data = pytest.mark.skipif(not DATA.exists(), reason="game data not installed")
TOOL = "calculate_character_dps"
# 100 fire damage, once a second, no crits: each expected DPS is plain arithmetic.
SPELL = {
    "base_damage_min": 100,
    "base_damage_max": 100,
    "base_crit_chance": 0,
    "base_cast_time": 1.0,
    "damage_types": ["fire"],
}


@pytest.fixture(scope="module")
def ask():
    server = PoE2BuildOptimizerMCP()

    async def call(tool, **arguments):
        """The way a real client calls: through the MCP library and its checks."""
        request = types.CallToolRequest(
            method="tools/call",
            params=types.CallToolRequestParams(name=tool, arguments=arguments),
        )
        handler = server.server.request_handlers[types.CallToolRequest]
        return (await handler(request)).root.content[0].text

    return call


def _number(text, label):
    return float(re.search(rf"{label}\D*([\d,.]+\d)", text)[1].replace(",", ""))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments, dps",
    [
        ({"added_damage": {"Cold": 50}}, 150),
        ({"enemy": {"Fire_Resistance": 50}}, 50),
        ({"enemy": {"fire_resistance": 50, "FIRE_PENETRATION": 20}}, 70),
        ({"enemy": {"fire_resistance": 10, "fire_penetration": 50}}, 100),
        ({"enemy": {"cold_resistance": 50}}, 100),
        ({"enemy": {"is_shocked": True}}, 120),
        ({"spell_stats": {**SPELL, "cooldown": 2}}, 50),
        (
            {"spell_stats": {**SPELL, "cooldown": 2}, "increased_cooldown_recovery": 100},
            100,
        ),
        (
            {"spell_stats": {**SPELL, "Damage_Effectiveness": 0.5}, "added_damage": {"fire": 50}},
            125,
        ),
        (
            {"spell_stats": {**SPELL, "base_crit_chance": 10}, "increased_crit_damage": 50},
            115,
        ),
        ({"more_multipliers": [25, -50]}, 62.5),
        (
            {"spell_stats": {**SPELL, "damage_types": ["Fire"]}, "enemy": {"fire_resistance": 50}},
            50,
        ),
        ({"has_archmage": True, "max_mana": 1000}, 140),
    ],
)
async def test_each_input_changes_the_dps_as_described(ask, arguments, dps):
    text = await ask(TOOL, **{"spell_name": "Test", "spell_stats": SPELL, **arguments})
    assert "Not used" not in text
    assert _number(text, "Total DPS") == pytest.approx(dps, abs=0.1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dot, dps",
    [
        ({"Ailments": [{"Type": "ignite", "Increased_Magnitude": 100}]}, 40),
        ({"ailments": [{"type": "ignite"}], "hit_damage_by_type": {"Fire": 500}}, 100),
        ({"skill_dot": {"base_dps": 100, "increased": 50, "uptime": 0.5}}, 75),
        ({"skill_dot": {"base_dps": 100, "damage_type": "Chaos"}}, 100),
    ],
)
async def test_damage_over_time_inputs(ask, dot, dps):
    text = await ask(TOOL, spell_name="Test", spell_stats=SPELL, dot=dot)
    assert "Not used" not in text
    assert _number(text, r"\+ DoT") == pytest.approx(dps, abs=0.1)


@pytest.mark.parametrize(
    "tool, arguments, note",
    [
        (TOOL, {"spell_stats": {"crit_chance": 5}}, "`spell_stats` has no key `crit_chance`"),
        (TOOL, {"dot": {"ailment": []}}, "Did you mean `ailments`"),
        (
            TOOL,
            {"dot": {"ailments": [{"type": "ignite", "magnitude": 50}]}},
            "`dot.ailments` has no key `magnitude`; it was not used. Did you mean `increased_magnitude`",
        ),
        (TOOL, {"dot": {"skill_dot": {"dps": 5}}}, "`dot.skill_dot` has no key `dps`"),
        (
            "reconcile_defensive_stats",
            {"tolerance_pct": {"fire": 5}},
            "Did you mean `fire_max_hit`",
        ),
    ],
)
def test_an_unknown_key_is_named(tool, arguments, note):
    notes = unused_options(tool, arguments, {name: {} for name in arguments})
    assert len(notes) == 1 and note in notes[0]


def test_a_stray_option_does_not_replace_the_spells_own_values():
    properties = {"spell_name": {"type": "string"}, "spell_stats": {"type": "object"}}
    typed = {"spell_name": "Fireball", "cooldown": 2}
    assert rename_options(TOOL, typed, properties) == typed


@pytest.mark.parametrize(
    "arguments, problem",
    [
        ({"spell_stats": {"damage_types": ["ice"]}}, "no damage type 'ice'"),
        ({"spell_stats": {"damage_types": "fire"}}, "must be a list"),
        ({"spell_stats": {"base_damage_min": "low"}}, "must be one number"),
        ({"dot": {"skill_dot": {"base_dps": 100, "uptime": 50}}}, "write 50% as 0.5"),
        ({"dot": {"skill_dot": {"base_dps": 1, "damage_type": "ice"}}}, "no damage type 'ice'"),
        ({"dot": {"ailments": {"type": "ignite"}}}, "must be a list"),
        ({"dot": {"ailments": [{"type": "ignite", "chance": "high"}]}}, "must be one number"),
        ({"dot": {"hit_damage_by_type": {"fire": [1, 2]}}}, "must be one number"),
        ({"dot": {"skill_dot": 5}}, "must be an object"),
        ({"spell_stats": SPELL, "dot": {"ailments": [{"type": "ignite"}]}}, ""),
        ({}, ""),
    ],
)
def test_wrong_values(arguments, problem):
    found = wrong_dps_value(arguments)
    assert problem in found and bool(problem) == bool(found)


def test_tolerances():
    assert "must be one number" in wrong_tolerance({"fire_max_hit": "x"})
    assert "below 0" in wrong_tolerance({"fire_max_hit": -5})
    assert not wrong_tolerance({"fire_max_hit": 0}) and not wrong_tolerance(None)


def test_unknown_tag_note():
    assert unknown_tags_note(["AoE", "fire"], ["Area", "Fire"]) == ""
    assert unknown_tags_note(["fir"], ["Fire", "Area"]) == (
        "> No gem has the tag `fir`. Tags: Area, Fire\n\n"
    )


@needs_data
@pytest.mark.asyncio
async def test_lists_name_a_tag_that_does_not_exist(ask):
    for tool, tag in (("list_all_supports", "fire"), ("list_all_spells", "Fire")):
        text = await ask(tool, filter_tags=["banana"])
        assert text.startswith("> No gem has the tag `banana`") and tag in text
        assert "No gem has the tag" not in await ask(tool, filter_tags=["fire"], limit=1)


@needs_data
@pytest.mark.asyncio
async def test_attack_ranking_says_what_it_leaves_out(ask):
    attacks = await ask("list_all_spells", gem_types=["Attack"], sort_by="dps", limit=1)
    assert "weapon's damage, which is not counted" in attacks
    assert "weapon's damage" not in await ask("list_all_spells", sort_by="dps", limit=1)
