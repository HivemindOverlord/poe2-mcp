"""Tools that show the same thing must show the same numbers.

list_all_spells, inspect_spell_gem and calculate_character_dps used to give
three different answers for spells whose hit is not in their first part.
"""

import asyncio
import re

import pytest

from src.calculator.v2_spell_db import resolve_spell_from_v2
from src.mcp_server import PoE2BuildOptimizerMCP


@pytest.fixture(scope="module")
def call():
    loop = asyncio.new_event_loop()
    server = PoE2BuildOptimizerMCP()
    loop.run_until_complete(server.initialize())

    def _call(tool, **arguments):
        return loop.run_until_complete(server.handle_call_tool(tool, arguments))[0].text

    yield _call
    loop.run_until_complete(server.cleanup())
    loop.close()


def _number(pattern, text):
    match = re.search(pattern, text)
    return float(match[1].replace(",", "")) if match else None


@pytest.fixture(scope="module")
def spells(call):
    """{name: its list_all_spells block}, names used by two gems left out."""
    text = call("list_all_spells", limit=500)
    blocks = re.split(r"^\*\*(?=[^*\n]+\*\* \()", text, flags=re.M)[1:]
    names = [b.split("**")[0] for b in blocks]
    return {n: b for n, b in zip(names, blocks) if names.count(n) == 1}


def test_spell_damage_agrees_between_list_and_dps_tool(call, spells):
    assert len(spells) > 100
    problems = []
    for name, block in spells.items():
        listed = _number(r"\(avg ([\d,]+)\)", block)
        dps = call("calculate_character_dps", spell_name=name, gem_level=20)
        used = _number(r"Base damage: ([\d.,]+)", dps)
        if listed is None and "DoT" in block:
            if "damage over time only" not in dps:
                problems.append((name, "DoT", dps[:60]))
        elif listed is not None and (used is None or abs(listed - used) > 1):
            problems.append((name, listed, used))
        elif listed is None and used:
            problems.append((name, None, used))
    assert not problems, problems


def test_spell_cast_time_and_cost_agree_between_list_and_inspect(call, spells):
    problems = []
    for name in list(spells)[::3] + ["Bonestorm", "Bitter Dead"]:
        block, text = spells[name], call("inspect_spell_gem", spell_name=name)
        cast = _number(r"Cast: ([\d.]+)s", block)
        if cast != _number(r"(?:Cast|Attack) Time\*\*: ([\d.]+)", text):
            problems.append((name, "cast time"))
        level_20 = text.partition("Level 20:")[2].partition("**Stat Sets")[0]
        cost = re.search(r"Cost: (\w+): ([\d.]+)", level_20)
        if cost and float(cost[2]) and f"{cost[1]}: {cost[2]}" not in block:
            problems.append((name, cost[0]))
    assert not problems, problems


def test_every_damage_type_of_the_hit_counts(call):
    text = call("calculate_character_dps", spell_name="Chayula's Grasp", gem_level=20)
    # Physical 133-199 plus Chaos 465-863; the chaos part used to be dropped.
    assert _number(r"Base damage: ([\d.]+)", text) == 830


@pytest.mark.parametrize(
    "spell,types",
    [
        ("Spark", ["lightning"]),  # tagged Cold too, so cold resistance was applied
        ("Detonate Dead", ["fire"]),
        ("Bunkerbuster", ["physical"]),
        ("Chayula's Grasp", ["chaos", "physical"]),
    ],
)
def test_damage_types_are_those_of_the_hit(spell, types):
    assert resolve_spell_from_v2(spell, gem_level=20)["damage_types"] == types


def test_resistance_uses_the_type_the_spell_deals(call):
    def total(**enemy):
        text = call("calculate_character_dps", spell_name="Spark", enemy=enemy)
        return _number(r"Total DPS\*\*: ([\d.]+)", text)

    assert total(cold_resistance=50) == total()
    assert total(lightning_resistance=50) == pytest.approx(total() / 2, rel=0.01)


@pytest.mark.parametrize("spell", ["Charged Staff", "Shock and Awe", "Slicing Winds"])
def test_buff_that_adds_attack_damage_is_not_a_spell_hit(spell):
    assert resolve_spell_from_v2(spell, gem_level=20) is None


def test_other_hits_are_named(call):
    text = call("calculate_character_dps", spell_name="Bitter Dead")
    assert "Core 2,404-3,606" in text


def test_dot_only_spell_says_what_to_call_next(call):
    text = call("calculate_character_dps", spell_name="Contagion", gem_level=20)
    assert "chaos 93.9/s" in text
    follow_up = call(
        "calculate_character_dps",
        spell_stats={"name": "Contagion"},
        dot={"skill_dot": {"base_dps": 93.9, "damage_type": "chaos", "increased": 100}},
    )
    assert "187.8 total sustained DPS" in follow_up


def test_support_list_shows_all_tags_and_no_tier_zero(call):
    pages = [call("list_all_supports", limit=500, sort_by="tier")]
    while more := re.search(r"Use offset=(\d+)", pages[-1]):
        pages.append(
            call("list_all_supports", limit=500, sort_by="tier", offset=int(more.group(1)))
        )
    text = "".join(pages)
    assert text.index("(Tier 1)") < text.index("(Tier unknown)")
    assert "Tier 0" not in text
    listed = re.search(r"\*\*Aftershock I Support\*\*.*\n.*Tags: (.*)", text)[1]
    inspected = call("inspect_support_gem", support_name="Aftershock I Support")
    assert f"**Tags**: {listed}" in inspected


def test_unknown_unique_base_is_stated(call):
    assert "**Base:** unknown" in call("inspect_unique", unique_name="Loreweave")
    assert "base unknown" in call("search_items", query="Loreweave")
