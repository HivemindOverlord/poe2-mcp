"""
rank_damage_builds against Path of Building, and only with skills that can fight a boss.

The expected numbers were read from headless PoB (commit 76a451c47): level 18 gem, no
supports, the class's strongest plain base at 20% quality, and the MODS below.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.calculator.v2_damage_model import Mod, compute_hit_dps
from src.calculator.v2_skill_db import find_skill, resolve_skill
from src.calculator.v2_stat_translate import stat_id_mods
from src.calculator.weapon_crafter import QUALITY, build_weapon, weapon_bases
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.build_ranker import NOT_SUSTAINED, _Evaluator, candidate_skills

MODS = [
    Mod("Damage", "INC", 100),
    Mod("CritChance", "INC", 50),
    Mod("Damage", "INC", 40, frozenset({"Area"})),
    Mod("Damage", "INC", 70, frozenset({"Projectile"})),
    Mod("Damage", "INC", 130, frozenset({"Melee"})),
    Mod("GainAs", "BASE", 20, damage_type="chaos"),
]


@pytest.mark.parametrize(
    "skill, weapon_class, hit, speed, crit",
    [
        ("Bone Cage", "Staff", 1158.8, 1.000, 22.50),
        ("Comet", "Staff", 2560.9, 0.417, 19.50),
        ("Ember Fusillade", "Staff", 672.9, 2.500, 10.50),  # projectile hit, not area
        ("Explosive Spear", "Spear", 452.0, 1.240, 7.50),
        ("Falling Thunder", "Warstaff", 2400.0, 0.840, 0.00),  # slam, not projectile
        ("Fireball", "Staff", 917.1, 0.833, 10.50),
        ("Ice Strike", "Warstaff", 1031.0, 1.960, 0.00),
        ("Lightning Arrow", "Bow", 661.1, 1.200, 7.50),
        ("Molten Blast", "One Hand Mace", 984.2, 1.400, 7.50),
        ("Sunder", "One Hand Mace", 2893.4, 1.400, 7.50),
        ("Thunderous Leap", "Spear", 1699.6, 1.550, 7.50),  # base with lightning damage
        ("Wing Blast", "Talisman", 1760.6, 1.200, 12.00),  # base with lightning damage
    ],
)
def test_skill_matches_pob(skill, weapon_class, hit, speed, crit):
    weapon = build_weapon(weapon_bases(weapon_class, top=1)[0], [])
    base, mods, _ = _Evaluator(resolve_skill(skill), MODS, {}).skill_and_mods(weapon, ())
    result = compute_hit_dps(base, mods)
    assert result.average_hit == pytest.approx(hit, rel=0.015)
    assert result.uses_per_second == pytest.approx(speed, rel=0.015)
    assert result.crit_chance == pytest.approx(crit, abs=0.05)


def test_quality_is_more_damage():
    """Game text: 'Martial Weapons gain 1% more Physical damage per Quality'."""
    from src.calculator.weapon_crafter import rollable_affixes

    base = weapon_bases("Two Hand Mace", top=1)[0]
    affix = next(
        a for a in rollable_affixes("Two Hand Mace") if set(a.stats) == {"local_physical_damage_+%"}
    )
    increased = affix.stats["local_physical_damage_+%"]
    expected = base["weapon"]["damage_max"] * (1 + increased / 100) * (1 + QUALITY / 100)
    assert build_weapon(base, [affix]).damage["physical"][1] == pytest.approx(expected)


def test_hidden_element_splits_the_base_damage():
    base = next(b for b in weapon_bases("Spear") if b["name"] == "Temple Spear")
    damage = build_weapon(base, []).damage
    assert damage["lightning"][1] == pytest.approx(base["weapon"]["damage_max"] * 0.5)
    assert damage["physical"][1] == pytest.approx(damage["lightning"][1] * (1 + QUALITY / 100))


def test_increased_crit_bonus_scales_a_weapon_crit_bonus():
    """'20% increased Critical Damage Bonus' on +124% gives 148.8%, not 144%."""
    mods, _ = stat_id_mods({"critical_strike_multiplier_+_vs_unique_enemies": 20})
    skill, base_mods, _ = _Evaluator(resolve_skill("Comet"), [], {}).skill_and_mods(None, ())
    result = compute_hit_dps(skill, base_mods + mods + [Mod("CritMultiplier", "BASE", 24)])
    assert result.crit_bonus == pytest.approx(148.8)


def test_skills_that_cannot_keep_hitting_a_boss_are_not_ranked():
    ranked = {spec.effect_id for spec in candidate_skills()}
    for effect_id in NOT_SUSTAINED:
        assert find_skill(effect_id), f"{effect_id} is not in the game data any more"
        assert effect_id not in ranked
    names = {resolve_skill(effect_id).name for effect_id in ranked}
    assert not names & {"Flame Wall", "Gladiator's Prowess"}
    assert {"Sunder", "Comet", "Ice Strike"} <= names


def _ask(**args):
    async def call():
        server = PoE2BuildOptimizerMCP()
        try:
            return (await server._handle_rank_damage_builds(args))[0].text
        finally:
            await server.cleanup()

    return json.loads(asyncio.run(call()))


def test_named_skills_that_are_left_out_say_why():
    result = _ask(skills=["Lightning Warp", "Sundr", "Comet"], kinds=["attack"])
    reasons = {s["skill"]: s["reason"] for s in result["skipped"]}
    assert result["builds"] == []
    assert "Culled" in reasons["Lightning Warp"]
    assert "no player skill" in reasons["Sundr"]
    assert "left out by kinds (attack)" in reasons["Comet"]


def test_one_skill_name_as_text_works():
    result = _ask(skills="Ember Fusillade")
    (build,) = result["builds"]
    assert build["skill"] == "Ember Fusillade" and build["dps"] > 0
    assert "Concentrated Area" not in build["supports"]  # its projectile hit is not area damage
