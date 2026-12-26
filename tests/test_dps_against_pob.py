"""calculate_character_dps against numbers from Path of Building's own engine.

Reference values: PoB-PoE2 commit 76a451c47 run through src/HeadlessWrapper.lua.
Each is one level 20, quality 0 gem on a new character, enemy resistances and
armour 0 unless given, modifiers entered as custom modifiers.
"""

import asyncio
import re

import pytest

from src.calculator.spell_dps_calculator import (
    CharacterModifiers,
    EnemyStats,
    SpellDPSCalculator,
    SpellStats,
)
from src.mcp_server import PoE2BuildOptimizerMCP

ALL_40 = {f"{t}_resistance": 40 for t in ("fire", "cold", "lightning", "chaos")}
COLD_0 = {**ALL_40, "cold_resistance": 0}
PEN_25 = {f"{t}_penetration": 25 for t in ("fire", "cold", "lightning")}

# (spell, tool arguments, PoB average hit, PoB casts per second)
POB = [
    ("Fireball", {}, 355.775, 0.8333),
    ("Fireball", {"increased_spell_damage": 80}, 640.395, 0.8333),
    ("Fireball", {"more_multipliers": [30, 20]}, 554.795, 0.8333),
    ("Fireball", {"increased_spell_damage": 50, "more_multipliers": [30]}, 693.895, 0.8333),
    ("Fireball", {"added_damage": {"cold": 100}}, 462.775, 0.8333),
    ("Fireball", {"increased_cast_speed": 40}, 355.775, 1.1667),
    ("Fireball", {"increased_crit_chance": 150}, 390.6875, 0.8333),
    ("Fireball", {"increased_crit_damage": 60}, 369.74, 0.8333),
    ("Fireball", {"added_crit_bonus": 150}, 367.4125, 0.8333),
    ("Fireball", {"enemy": ALL_40}, 213.465, 0.8333),
    ("Fireball", {"enemy": {**ALL_40, **PEN_25}}, 302.40875, 0.8333),
    ("Fireball", {"enemy": {"is_shocked": True}}, 426.93, 0.8333),
    # Two damage types, each against its own resistance
    ("Fireball", {"added_damage": {"cold": 100}, "enemy": COLD_0}, 320.465, 0.8333),
    ("Arc", {"added_damage": {"cold": 100}, "enemy": COLD_0}, 310.432, 0.9091),
    ("Spark", {"added_damage": {"cold": 100}, "enemy": COLD_0}, 183.229, 1.4286),
    # Archmage counts full hundreds of mana
    ("Fireball", {"has_archmage": True, "max_mana": 1100}, 512.53, 0.8333),
    ("Fireball", {"has_archmage": True, "max_mana": 2150}, 654.305, 0.8333),
    # Cooldown slower than the cast
    ("Frost Wall", {}, 259.185, 0.3330),
    ("Frost Wall", {"increased_cooldown_recovery": 50}, 259.185, 0.4968),
    ("Bunkerbuster", {}, 493.805, 0.25),
]


@pytest.fixture(scope="module")
def dps():
    loop = asyncio.new_event_loop()
    server = PoE2BuildOptimizerMCP()
    loop.run_until_complete(server.initialize())

    def call(**arguments):
        result = server.handle_call_tool("calculate_character_dps", arguments)
        return loop.run_until_complete(result)[0].text

    yield call
    loop.run_until_complete(server.cleanup())
    loop.close()


def _value(label, text):
    return float(re.search(rf"\*\*{label}\*\*: ([\d.]+)", text)[1])


@pytest.mark.parametrize("spell,arguments,hit,rate", POB)
def test_matches_pob(dps, spell, arguments, hit, rate):
    text = dps(spell_name=spell, gem_level=20, **arguments)
    assert _value("Average hit", text) == pytest.approx(hit, rel=0.005)
    # PoB rounds cooldowns up to a server tick, up to 1% slower
    assert _value("Casts/sec", text) == pytest.approx(rate, rel=0.012)
    assert _value("Total DPS", text) == pytest.approx(hit * rate, rel=0.015)


@pytest.mark.parametrize(
    "spell,arguments,note",
    [
        ("Frost Wall", {}, "Limited by its 3s cooldown"),
        ("Detonate Dead", {}, "corpse's life, which is NOT included"),
        ("Eternal Screams", {}, "triggered, not cast"),
        ("Firestorm", {}, "one hit per cast"),
        ("Flameblast", {"has_archmage": True, "max_mana": 2000}, "Archmage was ignored"),
    ],
)
def test_says_what_the_number_leaves_out(dps, spell, arguments, note):
    assert note in dps(spell_name=spell, **arguments)


def test_archmage_does_not_change_a_channelled_spell(dps):
    plain = dps(spell_name="Flameblast")
    archmage = dps(spell_name="Flameblast", has_archmage=True, max_mana=2000)
    assert _value("Average hit", plain) == _value("Average hit", archmage)


def test_mixed_base_hit_is_split_for_resistance_and_ailments():
    spell = SpellStats(
        "mixed", 100, 100, damage_types=["chaos"], base_damage_by_type={"chaos": 80, "physical": 20}
    )
    result = SpellDPSCalculator().calculate_dps(
        spell, CharacterModifiers(), EnemyStats(chaos_resistance=50)
    )
    assert result["average_hit"] == 60
    assert result["breakdown"]["expected_hit_by_type"] == {"chaos": 80, "physical": 20}
