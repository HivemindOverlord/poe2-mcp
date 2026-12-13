"""Tests for the 1.0 build optimizers: damage model, support beam search,
weapon crafter, ascendancy allocation and the build ranker."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.calculator.ascendancy_damage import ASCENDANCY_POINTS, ascendancy_classes, best_allocation
from src.calculator.v2_damage_model import Mod, SkillBase, compute_hit_dps
from src.calculator.v2_skill_db import resolve_skill, spell_base
from src.calculator.weapon_crafter import best_weapon, can_roll
from src.optimizer.build_ranker import ASSUMPTIONS, rank_builds
from src.optimizer.v2_support_optimizer import load_supports, optimize_supports

ROOT = Path(__file__).resolve().parents[1]


def _fire_spell(**kw) -> SkillBase:
    base = dict(
        name="Test Bolt",
        kind="spell",
        keywords=frozenset({"Spell", "Fire", "Hit"}),
        base_damage={"fire": (100.0, 200.0)},
        use_time=1.0,
        base_crit=10.0,
        added_effectiveness=1.0,
    )
    base.update(kw)
    return SkillBase(**base)


# ---- damage model ------------------------------------------------------------


def test_hit_dps_hand_math():
    # avg 150 x 1.5 inc x 1.2 more = 270; crit 10% x 2 = 20% at +100% -> x1.2 = 324;
    # 1.25 uses/s -> 405
    mods = [
        Mod("Damage", "INC", 50),
        Mod("Damage", "MORE", 20),
        Mod("Speed", "INC", 25),
        Mod("CritChance", "INC", 100),
    ]
    r = compute_hit_dps(_fire_spell(), mods)
    assert r.crit_chance == pytest.approx(20.0)
    assert r.uses_per_second == pytest.approx(1.25)
    assert r.dps == pytest.approx(405.0)


def test_resistance_and_cannot_crit():
    r = compute_hit_dps(_fire_spell(), [Mod("CannotCrit", "FLAG", 1)], {"fire": 50})
    assert r.crit_chance == 0.0
    assert r.dps == pytest.approx(75.0)  # 150 x 0.5, one use per second


def test_keyword_gate():
    attack_only = Mod("Damage", "MORE", 100, keywords=frozenset({"Attack"}))
    assert compute_hit_dps(_fire_spell(), [attack_only]).dps == pytest.approx(
        compute_hit_dps(_fire_spell(), []).dps
    )


def test_gain_as_uses_post_conversion_pool():
    skill = _fire_spell(
        base_damage={"physical": (100.0, 100.0)}, conversion={"physical": {"fire": 50}}
    )
    r = compute_hit_dps(
        skill, [Mod("GainAs", "BASE", 20, damage_type="cold"), Mod("CannotCrit", "FLAG", 1)]
    )
    # 50 phys + 50 fire, then 20% of 100 as cold
    assert r.per_type_hit["physical"] == pytest.approx(50)
    assert r.per_type_hit["fire"] == pytest.approx(50)
    assert r.per_type_hit["cold"] == pytest.approx(20)


# ---- skill lookup ------------------------------------------------------------


def test_resolve_spell_and_attack():
    spark = resolve_skill("Spark", 18)
    assert spark is not None and spark.kind == "spell"
    sb = spell_base(spark)
    assert sb.base_damage and sb.use_time > 0
    sunder = resolve_skill("Sunder", 18)
    assert sunder is not None and sunder.kind == "attack"
    assert "Two Hand Mace" in sunder.weapon_classes
    assert sunder.base_multiplier > 1


# ---- support optimizer -------------------------------------------------------


def test_support_optimizer_uses_1_0_data_and_skips_unsustained():
    spec = resolve_skill("Spark", 18)
    sb = spell_base(spec)
    plan = optimize_supports(sb, [Mod("Damage", "INC", 100)])
    assert 1 <= len(plan.names) <= 5
    picked = set(plan.names)
    assert not picked & {"Hourglass", "Extraction", "Hit and Run"}
    by_name = {s.name: s for s in load_supports()}
    assert all(by_name[n].tier >= 1 for n in plan.names)
    assert plan.result.dps > plan.baseline_dps * 2


# ---- weapon crafter ----------------------------------------------------------


def test_can_roll_first_match():
    assert can_roll("MoreSpellDamageOnTwoHandWeapon8", ["staff", "two_hand_weapon", "default"])
    assert not can_roll("MoreSpellDamageOnTwoHandWeapon8", ["sword", "one_hand_weapon", "default"])


def test_best_staff_has_one_gem_level_affix():
    spec = resolve_skill("Spark", 18)
    sb = spell_base(spec)

    def score(w):
        return compute_hit_dps(sb, list(w.global_mods)).dps * (1 + 0.1 * len(w.gem_levels))

    craft = best_weapon("Staff", score, top_bases=1, prefix_pool=6, suffix_pool=5)
    assert craft is not None
    assert len(craft.weapon.affixes) <= 6
    assert sum(1 for a in craft.weapon.affixes if "skill_gem_level_+" in a) <= 1


# ---- ascendancy --------------------------------------------------------------


def test_ascendancy_allocation_respects_points():
    classes = ascendancy_classes()
    assert "Invoker" in classes and "Lich" in classes
    sb = spell_base(resolve_skill("Spark", 18))
    choice = best_allocation("Invoker", lambda m: compute_hit_dps(sb, list(m)).dps)
    assert 0 < choice.points_used <= ASCENDANCY_POINTS
    assert choice.score >= compute_hit_dps(sb, []).dps


# ---- ranker + MCP registration ----------------------------------------------


def test_rank_builds_small_list():
    out = rank_builds(top_n=2, skills=["Spark", "Fireball"], ascendancy_keep=1, screen_keep=2)
    builds = out["builds"]
    assert len(builds) == 2
    assert builds[0]["dps"] >= builds[1]["dps"]
    for b in builds:
        assert b["supports"] and b["weapon"] and b["ascendancy"]
    assert out["assumptions"] == ASSUMPTIONS


def test_tools_registered():
    src = (ROOT / "src" / "mcp_server.py").read_text(encoding="utf-8")
    names = re.findall(r'types\.Tool\(\s*name="([^"]+)"', src)
    for tool in ("find_best_supports", "rank_damage_builds"):
        assert tool in names
        assert f'elif name == "{tool}"' in src
