"""Crit chance scaling and 1.0 data lookup for calculate_character_dps.

- "increased critical hit chance" multiplies the skill's base crit chance
  (PoE2), it does not add percentage points.
- The handler resolves spells from skill_gems_v2.json before the built-in
  placeholder SPELL_DATABASE, so Fireball / Spark / Arc use patch data.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.calculator.spell_dps_calculator import (  # noqa: E402
    CharacterModifiers,
    SpellDPSCalculator,
    SpellStats,
)


def _spell(crit: float) -> SpellStats:
    return SpellStats(
        name="t",
        base_damage_min=100,
        base_damage_max=100,
        base_crit_chance=crit,
        base_cast_time=1.0,
        damage_types=["fire"],
    )


def test_increased_crit_chance_scales_base_multiplicatively():
    calc = SpellDPSCalculator()
    res = calc.calculate_dps(_spell(10.0), CharacterModifiers(increased_crit_chance=100.0))
    assert res["crit_chance"] == pytest.approx(20.0)


def test_increased_crit_chance_does_nothing_without_base_crit():
    calc = SpellDPSCalculator()
    res = calc.calculate_dps(_spell(0.0), CharacterModifiers(increased_crit_chance=300.0))
    assert res["crit_chance"] == 0.0


def test_v2_data_wins_over_placeholder_database():
    """resolve_spell_from_v2 has Fireball; the handler must use it, not 20-120."""
    from src.calculator.v2_spell_db import resolve_spell_from_v2

    v2 = resolve_spell_from_v2("Fireball", gem_level=20)
    if v2 is None:
        pytest.skip("skill_gems_v2.json not shipped in this checkout")
    placeholder = SpellDPSCalculator.SPELL_DATABASE["fireball"]
    assert (v2["base_damage_min"], v2["base_damage_max"]) != (
        placeholder.base_damage_min,
        placeholder.base_damage_max,
    )

    import asyncio

    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP()
    out = asyncio.run(
        server._handle_calculate_character_dps({"spell_name": "Fireball", "gem_level": 20})
    )[0].text
    assert "skill_gems_v2.json" in out
    assert "built-in SPELL_DATABASE" not in out
