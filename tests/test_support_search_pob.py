"""
pob_find_best_supports must only recommend supports a player can really use.

Found by running the search on real 1.0 builds in headless PoB: it picked supports that
make the skill nearly unusable, ranked per-hit skills by hit size, and named gem levels
that do not exist. Runs without PoB (fake client, toy numbers, real support data).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from src.optimizer import support_search as ss
from src.optimizer.gear_upgrade import SkillMeasurer, format_gear_report, per_second
from src.optimizer.support_validation import load_rule_data

RECORDS = {
    "A": {"gem_name": "Plain", "tier": 1, "max_level": 40},
    "B": {"gem_name": "Rager", "tier": 4, "effects": {}},
    "C": {
        "gem_name": "Slow Glass",
        "tier": 1,
        "effects": {"support_hourglass_display_cooldown_time_ms": 10000},
    },
    "D": {"gem_name": "Relic", "tier": 0, "gem_tags": ["support", "lineage"]},
    "E": {"gem_name": "Leftover", "tier": 0},
    "F": {"gem_name": "Two Kinds", "tier": 1, "gem_family": ["Area", "Focus"]},
    "G": {"gem_name": "Focus Only", "tier": 1, "gem_family": ["Focus"]},
}
RECORDS["B"]["effects"]["support_rageforged_consumes_X_rage_to_enrage_skill_use"] = 10
GAIN = {
    "Plain": 1.1,
    "Rager": 1.3,
    "Slow Glass": 9.0,
    "Relic": 5.0,
    "Leftover": 7.0,
    "Two Kinds": 1.4,
    "Focus Only": 1.35,
}
SKILLS = [{"name": "Zap", "granted_effect": {"effect_id": "Z", "skill_types": ["Spell"]}}]


class FakePoB:
    """Zap in group 1; group 2 holds another skill with ``other`` supports."""

    def __init__(self, supports: List[str], other: Optional[List[str]] = None):
        self.supports, self.other = list(supports), list(other or [])
        self.name = "Open build"

    def ping(self) -> Dict[str, Any]:
        return {"build_name": self.name}

    def get_build(self, format: str = "xml") -> Dict[str, Any]:
        return {"xml": "|".join(["", *self.supports]) or "|"}

    def load_build(self, xml: str = "", code: Optional[str] = None, name: str = "") -> Dict:
        self.supports = [s for s in xml.split("|") if s]
        self.name = name
        return {"success": True}

    def get_main_skill(self) -> Dict[str, Any]:
        return {"skill_name": "Zap", "main_socket_group": 1}

    def get_skills(self) -> Dict[str, Any]:
        def group(index: int, names: List[str]) -> Dict[str, Any]:
            gems = [{"name": n, "enabled": True} for n in names]
            return {"index": index, "enabled": True, "gems": gems}

        return {"skillGroups": [group(1, ["Zap", *self.supports]), group(2, self.other)]}

    def get_skill_parts(self, group_index: Optional[int] = None) -> Dict[str, Any]:
        return {"skills": [{"name": "Zap"}] if group_index == 1 else []}

    def set_displayed_skill(self, *args: Any) -> Dict[str, Any]:
        return {}

    def set_group_supports(self, index: int, supports: list) -> Dict[str, Any]:
        self.supports = [g["name"] for g in supports]
        return {"gems": [{"name": n, "valid": True} for n in self.supports]}

    def get_output(self, keys: Optional[list] = None) -> Dict[str, Any]:
        dps = 1000.0
        for name in self.supports:
            dps *= GAIN[name]
        return {"CombinedDPS": dps, "TotalEHP": 5000}


def search(supports: List[str], other: Optional[List[str]] = None, slots: int = 5):
    rules = ss.SupportRuleData.from_records(RECORDS, SKILLS)
    report = ss.find_best_supports(FakePoB(supports, other), rules=rules, max_supports=slots)
    return report, {s["name"] for s in report["best"]["supports"]}


def test_usage_limits_and_leftovers_are_never_added_but_named():
    report, best = search(["Plain"])
    assert best == {"Plain", "Rager", "Relic", "Two Kinds"}
    text = ss.format_support_report(report)
    assert "- Slow Glass: gives the skill a 10 s cooldown" in text
    assert "1 supports without a tier" in text
    assert "- Rager: spends 10 Rage per use" in text


def test_a_limited_support_the_player_already_uses_may_stay():
    report, best = search(["Slow Glass"])
    assert "Slow Glass" in best
    assert "gives the skill a 10 s cooldown" in report["costs"]["Slow Glass"]


def test_lineage_support_of_another_skill_is_not_used_twice():
    report, best = search(["Plain"], other=["Relic"])
    assert "Relic" not in best
    assert "one copy allowed: Relic" in ss.format_support_report(report)


def test_gem_in_two_categories_blocks_both():
    _, best = search([])
    assert not {"Two Kinds", "Focus Only"} <= best


def test_supports_are_level_one():
    report, _ = search(["Plain"])
    assert {s["level"] for s in report["best"]["supports"]} == {1}


def test_real_supports_know_their_limits():
    known = ss.all_supports(load_rule_data())
    for name, words in {
        "Hourglass": "10 s cooldown",
        "Zerphi's Infamy": "50 Glory",
        "Garukhan's Resolve": "12 Combo",
        "Hit and Run": "move before",
        "Dauntless": "stand still for 1.5 s",
    }.items():
        assert words in " ".join(known[name].limits), name
    assert known["Rageforged I"].costs == ("spends 10 Rage per use",)
    assert known["Bleed IV"].untiered and known["Fire Penetration II"].untiered
    for name in ("Elemental Penetration", "Dialla's Desire", "Concentrated Area"):
        assert not known[name].untiered and not known[name].limits, name
    assert known["Chaos Attunement"].level == 1


def test_every_listed_stat_is_still_in_the_game_data():
    stats = {k for r in load_rule_data()._unique_supports() for k in (r.get("effects") or {})}
    assert set(ss.USAGE_LIMITS) | set(ss.USE_COSTS) <= stats


# 100 per hit, 2 uses per second, 500 per second from poison
PER_HIT = {
    "CombinedDPS": 100,
    "AverageDamage": 100,
    "TotalDPS": 200,
    "TotalDotDPS": 500,
    "Speed": 2,
}


def test_per_hit_display_becomes_damage_per_second():
    out = per_second(PER_HIT)
    assert out["CombinedDPS"] == pytest.approx(700) and out["PerHitInPoB"]


def test_per_hit_display_keeps_impale_culling_and_reservation():
    # bracket 100 + 30 impale; culling 1.1; reservation 1.2
    out = per_second(
        {
            **PER_HIT,
            "ImpaleDPS": 30,
            "CombinedDPS": 130 * 1.1 * 1.2,
            "CullingDPS": 130 * 0.1,
            "ReservationDpsMultiplier": 1.2,
        }
    )
    assert out["CombinedDPS"] == pytest.approx((200 + 500 + 30 * 2) * 1.1 * 1.2)


@pytest.mark.parametrize(
    "out",
    [
        {**PER_HIT, "CombinedDPS": 700},  # PoB already shows a rate
        {"CombinedDPS": 700, "TotalDotDPS": 700},  # damage over time only
        {"CombinedDPS": 100, "AverageDamage": 100, "TotalDPS": 100, "Speed": 1},
        {"CombinedDPS": 0},
        {},
    ],
)
def test_rates_are_left_alone(out):
    assert per_second(out) == out


def test_cooldown_support_is_no_gain_on_a_per_hit_skill():
    """The bug: PoB drops the per-hit display once the skill has a cooldown."""
    with_cooldown = {
        "CombinedDPS": 163,
        "AverageDamage": 130,
        "TotalDPS": 13,
        "TotalDotDPS": 150,
        "Speed": 0.1,
    }
    assert per_second(with_cooldown)["CombinedDPS"] < per_second(PER_HIT)["CombinedDPS"]


def test_both_searches_measure_per_second():
    class PerHit(FakePoB):
        def get_output(self, keys: Optional[list] = None) -> Dict[str, Any]:
            return {k: v for k, v in {**PER_HIT, "TotalEHP": 5000}.items() if k in keys}

    assert SkillMeasurer(PerHit([])).measure("|")["CombinedDPS"] == pytest.approx(700)
    rules = ss.SupportRuleData.from_records(RECORDS, SKILLS)
    report = ss.find_best_supports(PerHit([]), rules=rules)
    assert report["current"]["dps"] == 700
    assert "damage per hit" in ss.format_support_report(report)
    gear = {"slot": "Ring 1", "mode": "uniques", "per_hit_in_pob": True, "candidates": []}
    assert "damage per hit" in format_gear_report(gear)
