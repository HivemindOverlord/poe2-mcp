"""Affixes a rule keeps out of a rare: repair them with a second swap, or name them.

Found on real builds: attack speed on gloves was dropped for its mana cost although swapping
in mana leech as well made it legal (+4%), and "+3 to Level of all Projectile Skills" on an
amulet (+47%) was dropped without a word.
"""

import pytest

from src.optimizer import gear_upgrade as gu

BASE = {"CombinedDPS": 100.0, "TotalEHP": 1000.0, "ManaPerSecondCost": 10.0}


def affix(name, dps=0, cost=0, leech=0, kind="Suffix"):
    values = {"dps": dps, "cost": cost, "leech": leech}
    return {"type": kind, "group": name, "lines": [name], "level": 1, **values}


CRIT, RES = affix("crit", 10), affix("res", 1)
SPEED, LEECH = affix("speed", 40, cost=100), affix("leech", leech=100)


def measure(affixes):
    return {
        "CombinedDPS": 100.0 + sum(a["dps"] for a in affixes),
        "TotalEHP": 1000.0,
        "ManaPerSecondCost": 10.0 + sum(a["cost"] for a in affixes),
        "ManaLeechGainRate": float(sum(a["leech"] for a in affixes)),
    }


def search(pool):
    held = {}
    screen = gu._screen(measure, pool)
    chosen, steps = gu._greedy(measure, pool, 0, 2, BASE, held=held)
    gu._repair(measure, gu._relief_affixes(screen, measure([])), chosen, steps, held, BASE)
    return chosen, steps, gu._held_back(held, chosen, measure(chosen)["CombinedDPS"], BASE)


def test_second_swap_makes_a_rule_breaking_affix_legal():
    chosen, steps, held = search([SPEED, CRIT, RES, LEECH])
    assert {a["group"] for a in chosen} == {"speed", "leech"}
    assert gu.violation(measure(chosen), BASE) == 0
    assert steps[-1]["type"] == "Two swaps at once" and held == []


def test_affix_without_a_repair_is_named_with_its_cost():
    chosen, _, held = search([SPEED, CRIT, RES])
    assert {a["group"] for a in chosen} == {"crit", "res"}
    assert [h["lines"] for h in held] == [["speed"]]
    assert held[0]["dps"] == 150 and held[0]["dps_change_pct"] == 50.0
    assert "exceed recovery by 110 " in held[0]["reason"] and "now: 10)" in held[0]["reason"]


def test_nothing_is_held_back_when_no_rule_is_broken():
    assert search([CRIT, RES])[2] == []


@pytest.mark.parametrize("held", [[], None])
def test_report_section(held):
    row = {"name": "Crafted Ceiling", "base": "Gloves", "dps": 111, "dps_change_pct": 11.0}
    row.update({"ehp": 1000, "valid": True, "reject": "", "text": "x"})
    report = {"slot": "Gloves", "mode": "rare_ceiling", "base": {"dps": 100, "ehp": 1000}}
    report.update({"skill": "Spark", "candidates": [row], "held_back": held})
    assert "Held back" not in gu.format_gear_report(report)
    reason = "Dex requirement unmet"
    report["held_back"] = [
        {"lines": ["speed"], "dps": 150, "dps_change_pct": 50.0} | {"reason": reason}
    ]
    text = gu.format_gear_report(report)
    assert "- speed: 150 DPS (+50.0%), but Dex requirement unmet" in text


def test_screened_affixes_still_list_the_best_single_ones():
    top = gu._single_top(gu._screen(measure, [RES, SPEED, CRIT]), 2)
    assert [t["lines"] for t in top] == [["speed"], ["crit"]]
