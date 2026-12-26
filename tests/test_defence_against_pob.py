"""Defence values checked against Path of Building's own engine.

Reference numbers come from PoB2 (commit 76a451c47) run headless:
``calcs.hitChance`` / ``calcs.monsterHitChance`` in src/Modules/CalcDefence.lua.
The max-hit builds are invented; no player build is stored here.
"""

from __future__ import annotations

import re

import pytest

from src.calculator.defense_calculator import DefenseCalculator
from src.calculator.reconcile_poe_ninja import (
    defence_modifiers,
    enemy_penetration,
    local_max_hits,
    max_hit_taken,
    reconcile_pob_stats,
)
from src.knowledge.formulas import get_formula
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

# (evasion, accuracy, PoB player hit chance, PoB monster hit chance)
POB_HIT_CHANCES = [
    (1000, 500, 78, 68),
    (5000, 2000, 71, 63),
    (1000, 1000, 96, 81),
    (15000, 2844, 48, 46),
    (14188, 2844, 50, 47),
    (300, 2844, 100, 98),
    (20000, 1000, 18, 21),
    (100000, 500, 5, 7),
    (2000, 3000, 100, 86),
]


@pytest.mark.parametrize("evasion,accuracy,player_hit,monster_hit", POB_HIT_CHANCES)
def test_hit_chances_match_pob(evasion, accuracy, player_hit, monster_hit):
    calc = DefenseCalculator()
    ours = calc.calculate_evasion_chance(evasion, accuracy).hit_chance_percent
    assert ours == pytest.approx(monster_hit, abs=0.51)
    assert calc.calculate_player_hit_chance(accuracy, evasion) == pytest.approx(
        player_hit, abs=0.51
    )


@pytest.mark.parametrize("target", [30.0, 50.0, 81.0, 95.0])
def test_evasion_needed_is_the_inverse(target):
    calc = DefenseCalculator()
    evasion = calc.evasion_needed_for_hit_chance(target, 2000)
    result = calc.calculate_evasion_chance(evasion, 2000)
    assert result.hit_chance_percent == pytest.approx(target, abs=0.01)


def test_enemy_penetration_follows_the_pob_config():
    assert enemy_penetration(None)["fire"] == 3.0  # PoB's default Pinnacle boss
    assert enemy_penetration({"enemyIsBoss": "None"})["cold"] == 0.0
    assert enemy_penetration({"enemyIsBoss": "Uber"})["lightning"] == 8.0
    typed = enemy_penetration({"enemyIsBoss": "Uber", "enemyFirePen": "0"})
    assert (typed["fire"], typed["cold"]) == (0.0, 8.0)


def test_penetration_only_lowers_positive_resistance():
    assert max_hit_taken(2800, 75, enemy_pen_pct=3) == 10000
    assert max_hit_taken(1000, 2, enemy_pen_pct=3) == 1000
    assert max_hit_taken(1500, -50, enemy_pen_pct=3) == 1000


def test_modifiers_are_read_from_stat_lines():
    lines = [
        "+20% of Armour also applies to Elemental Damage",
        "+15% of Armour also applies to Fire Damage",
        "Body Armour grants +10% of Armour also applies to Chaos Damage",
        "+40% of Armour also applies to Elemental Damage while Shapeshifted",
        "8% of Damage is taken from Mana before Life",
        "20% of Damage is taken from Mana before Life if you've used a Mana Flask in the past 8 seconds",
    ]
    mods = defence_modifiers(lines)
    assert mods.armour_applies == {"fire": 35, "cold": 20, "lightning": 20, "chaos": 10}
    assert mods.mana_before_life_pct == 8
    assert defence_modifiers(lines, has_body_armour=False).armour_applies["chaos"] == 0
    everything = defence_modifiers(["All Damage is taken from Mana before Life"])
    assert everything.mana_before_life_pct == 100


def test_armour_raises_elemental_max_hit_when_it_applies():
    base = {"life": 2000, "energy_shield": 0, "armour": 10000, "resists": {"fire": 75}}
    without = local_max_hits(**base)["fire_max_hit"]
    applied = local_max_hits(**base, armour_applies={"fire": 100})["fire_max_hit"]
    assert without == 8000
    # at the solution, resistance and armour together take the hit down to the pool
    taken = applied * (1 - 10000 / (10000 + 10 * applied)) * 0.25
    assert taken == pytest.approx(2000, abs=1)


def _player(scale: float = 1.0) -> dict:
    # 2,016 pool, 75/65/75 elemental resistance, default 3% penetration
    return {
        "LifeRecoverable": 2016,
        "FireResist": 75,
        "ColdResist": 65,
        "LightningResist": 75,
        "ChaosResist": 0,
        "PhysicalMaximumHitTaken": 2016 * scale,
        "FireMaximumHitTaken": 7200 * scale,
        "ColdMaximumHitTaken": 5305 * scale,
        "LightningMaximumHitTaken": 7200 * scale,
        "ChaosMaximumHitTaken": 2016 * scale,
    }


def test_max_hits_match_pob_with_default_penetration():
    report = reconcile_pob_stats(_player())
    assert {d.stat: round(d.pct_delta, 1) for d in report.deltas} == {
        "physical_max_hit": 0.0,
        "fire_max_hit": 0.0,
        "cold_max_hit": 0.0,
        "lightning_max_hit": 0.0,
        "chaos_max_hit": 0.0,
    }
    assert not any("Every damage type" in note for note in report.notes)


def test_missing_shared_layer_is_named():
    report = reconcile_pob_stats(_player(scale=1 / 0.7))
    assert any("Every damage type is about 30% below PoB" in note for note in report.notes)


@pytest.mark.asyncio
async def test_reconcile_tool_reads_config_tree_and_items():
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP()

    class _Node:
        def __init__(self, stats):
            self.stats = stats

    class _Resolver:
        """1 is always on; 2 and 3 belong to weapon sets 1 and 2; 4 is ascendancy."""

        STATS = {
            1: ["4% of Damage is taken from Mana before Life"],
            2: ["8% of Damage is taken from Mana before Life"],
            3: ["50% of Damage is taken from Mana before Life"],
            4: ["20% of Damage is taken from Mana before Life"],
        }

        def resolve_many(self, node_ids, ascendancy=None):
            return [_Node(self.STATS[n]) for n in node_ids]

    server.passive_tree_resolver = _Resolver()
    build = {
        "stats": {"player": {**_player(), "ManaUnreserved": 500, "Armour": 1000}},
        "config": {"enemyIsBoss": "Uber"},
        "active_weapon_set": 1,
        "tree": {
            "allocated_nodes": [1, 2, 3],
            "ascendancy_nodes": [4],
            "weapon_set_nodes": {"1": [2], "2": [3]},
        },
        "items": [
            {
                "slot": "Body Armour",
                "equipped": True,
                "weapon_set": None,
                "mods": ["+30% of Armour also applies to Elemental Damage"],
            },
            {
                "slot": "Ring 1",
                "equipped": False,
                "weapon_set": None,
                "mods": ["+99% of Armour also applies to Chaos Damage"],
            },
        ],
    }
    text = (await server._handle_reconcile_defensive_stats({"pob_build": build}))[0].text
    assert "32% of damage taken from Mana before Life" in text
    assert "fire 8%, cold 8%, lightning 8%" in text
    assert "Armour also applies to: fire 30%, cold 30%, lightning 30%" in text


def test_formula_texts_match_the_calculator():
    accuracy = str(get_formula("accuracy"))
    assert "1.25" in accuracy and "0.95" in accuracy and "/ 4" not in accuracy
    assert "Always hit but never crit" not in accuracy

    block = str(get_formula("block"))
    assert "50%" in block and "90%" in block
    assert "65% damage" not in block and "typically 75%" not in block

    assert "capped at 90% in PoE2" not in str(get_formula("ehp"))


def test_mechanic_texts_match_the_calculator():
    mechanics = PoE2MechanicsKnowledgeBase().mechanics
    accuracy, evasion = mechanics["accuracy"], mechanics["evasion"]
    assert "Evasion/4" not in str(vars(accuracy))
    assert "roughly 50%" not in str(vars(evasion))

    calc = DefenseCalculator()
    # every worked example in the text is what the calculator returns
    examples = re.findall(
        r"(\d+) accuracy vs (\d+) evasion: .*?(\d+)% hit chance", accuracy.calculation_formula
    )
    assert len(examples) == 4
    for acc, eva, shown in examples:
        assert calc.calculate_player_hit_chance(int(acc), int(eva)) == pytest.approx(
            int(shown), abs=0.51
        )
    for multiple, shown in ((1, 19), (4, 47.5), (10, 68)):
        assert f"{shown}% evade" in evasion.calculation_formula
        evade = calc.calculate_evasion_chance(multiple * 1000, 1000).evade_chance_percent
        assert evade == pytest.approx(shown, abs=0.51)
