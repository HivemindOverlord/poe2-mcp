"""Gem numbers read like the game's own tooltip.

Checked once against 110 real gems for sale; the requirements below are from those tooltips.
"""

import pytest
import pytest_asyncio

from src.gem_view import (
    add_use_details,
    attribute_requirement,
    cost_text,
    requirement_text,
    uses_weapon_time,
)
from src.mcp_server import PoE2BuildOptimizerMCP


@pytest_asyncio.fixture
async def ask():
    server = PoE2BuildOptimizerMCP()
    await server.initialize()

    async def call(tool, **arguments):
        return (await server.handle_call_tool(tool, arguments))[0].text

    yield call
    await server.cleanup()


@pytest.mark.parametrize(
    "level, weight, needed",
    [(10, 50, 13), (41, 50, 41), (58, 100, 103), (52, 100, 92), (84, 100, 147), (0, 100, 0)],
)
def test_attribute_requirement_matches_real_gems(level, weight, needed):
    assert attribute_requirement(level, weight) == needed


def test_requirement_text():
    assert requirement_text(10.0, {"str": 50, "dex": 0, "int": 50}) == "Level 10, 13 Str, 13 Int"
    assert requirement_text(0.0, {"int": 100}) == "none"
    assert requirement_text(36.0, None) == "Level 36"


@pytest.mark.parametrize(
    "cost_type, value, text",
    [
        ("Mana", 104, "Mana: 104"),
        ("ManaPerMinute", 4401, "73.3 Mana per second"),
        ("ManaPerMinute", 3805, "63.4 Mana per second"),
        ("ManaPerMinute", 600, "10 Mana per second"),
        ("ManaPercentPerMinute", 60, "1% of Mana per second"),
        ("LifePercent", 5, "5% of Life"),
        ("Mana", "N/A", "Mana: N/A"),
        ("ManaPerMinute", "N/A", "ManaPerMinute: N/A"),
    ],
)
def test_cost_text(cost_type, value, text):
    assert cost_text(cost_type, value) == text


def test_only_attacks_with_the_filler_cast_time_use_the_weapon():
    assert uses_weapon_time(["Attack"], 1.0)
    assert not uses_weapon_time(["Attack"], 0.6) and not uses_weapon_time(["Spell"], 1.0)


def test_use_details_are_copied_by_level():
    levels = {"1": {}, "2": {"storedUses": 5}}
    add_use_details(
        levels, [{"storedUses": 3, "additionalAttackTime": 0.35}, {"storedUses": 2}, {}]
    )
    assert levels == {"1": {"storedUses": 3, "additionalAttackTime": 0.35}, "2": {"storedUses": 5}}
    add_use_details(levels, None)


@pytest.mark.asyncio
async def test_inspect_spell_gem_reads_like_the_tooltip(ask):
    grenade = await ask("inspect_spell_gem", spell_name="Explosive Grenade", level=11)
    assert "Requires: Level 41, 41 Str, 41 Dex" in grenade
    assert "Cooldown: 5.0s (3 uses)" in grenade
    assert "**Attack Time**: that of your weapon" in grenade and "Cast Time" not in grenade
    assert "Str 50" not in grenade
    channelled = await ask("inspect_spell_gem", spell_name="Flameblast", level=20)
    assert "Mana per second" in channelled and "PerMinute" not in channelled


@pytest.mark.asyncio
async def test_supports_and_lists(ask):
    support = await ask("inspect_support_gem", support_name="Durability I")
    assert "**Reservation Multiplier**: 110%" in support
    assert "no attribute requirement of its own" in support
    listed = await ask("list_all_spells", filter_tags=["Channel"], limit=20)
    assert "Mana per second" in listed and "PerMinute" not in listed


@pytest.mark.asyncio
async def test_belts_have_at_most_two_charm_slots(ask):
    belt = await ask("inspect_base_item", item_name="Double Belt")
    assert "Has (1-2) Charm Slots (1 below item level 30)" in belt and "(1-3)" not in belt
    sources = await ask("find_stat_sources", query="charm slots")
    assert "(1-2) Charm Slots" in sources and "(1-3) Charm Slot" not in sources
