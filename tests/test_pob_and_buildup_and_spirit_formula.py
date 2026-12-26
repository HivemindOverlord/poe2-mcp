"""
get_formula on 80 real 1.0 builds: 'stun' counted Cold damage towards Heavy Stun,
which the game text rules out; 'spirit' knew no 'less' modifiers and no Blasphemy,
Companions or Life reservation; Freeze, Electrocute and Pin had no entry.

Numbers: headless PoB 0.28.1 (commit 60e8e7c4b); only the formulas' inputs are kept.
"""

import json
import math
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULAS, get_formula

GAME = PROJECT_ROOT / "data" / "game"
POISE = 236905 * 56.28  # a pinnacle boss


@pytest.mark.parametrize(
    "physical, cold, other, bonuses, increased, pob",
    [
        (722407, 9355, 30781 + 233317 + 44901, 1.5, 1.51, 22.8084),
        (44321, 161294, 423351 + 23344, 1.5, 0, 3.3486),
        (11104, 177262, 10033 + 31274, 1, 0.10, 0.2774),
        (0, 324935, 120938, 1, 0, 0.5261),  # counting the Cold part gives 3.7 times this
        (0, 125605, 7826 + 6266 + 12730, 1.5, 1.67, 0.4673),
    ],
)
def test_heavy_stun_leaves_cold_out(physical, cold, other, bonuses, increased, pob):
    buildup = 0.58 * (physical * 1.5 + other) / POISE * bonuses * (1 + increased)
    assert 100 * buildup == pytest.approx(pob, rel=0.002)
    assert "Leave Cold damage out of Damage_Dealt" in FORMULAS["stun"]["expanded"]


@pytest.mark.parametrize(
    "cold, increased, more, pob",
    [(9355, 0, 1, 0.1473), (177262, 0.65, 1.675, 7.7162), (125605, 2.07, 1, 6.0735)],
)
def test_freeze_buildup(cold, increased, more, pob):
    assert 210 * cold / POISE * (1 + increased) * more == pytest.approx(pob, rel=0.002)
    row = next(l for l in FORMULAS["buildup"]["expanded"].splitlines() if l.startswith("Freeze "))
    assert [c.strip() for c in row.split("|")][1:3] == ["2.1", "Cold"]


def test_buildup_table_follows_the_threshold():
    rows = [
        [float(c.replace(",", "")) for c in line.split("|")]
        for line in FORMULAS["buildup"]["reference_table"].splitlines()
        if line[:1].isdigit()
    ]
    assert len(rows) == 6
    for _, poise, normal, boss in rows:
        assert normal == pytest.approx(poise / 2.1, abs=1)
        assert boss == pytest.approx(poise * 18.78 / 2.1, abs=1)


@pytest.mark.parametrize("word", ["freeze", "electrocute", "pin", "freeze buildup"])
def test_buildup_is_found_by_its_effects(word):
    assert get_formula(word)["name"] == FORMULAS["buildup"]["name"]


@pytest.mark.parametrize(
    "skill, support, more, efficiency, more_efficiency, pob",
    [
        (30, 1, 1, 0.26, 0.8, 30),
        (30, 1, 1, 0.46, 0.8, 26),
        (100 + 15, 1, 0.5, 0, 1, 58),
        (30, 1, 1, 0, 0.5, 60),
        (60, 1.4, 1, 0.10, 1, 76),  # Blasphemy with one Curse
        (120, 1, 1, 0.18, 1, 102),  # Blasphemy with two
    ],
)
def test_spirit_of_one_skill(skill, support, more, efficiency, more_efficiency, pob):
    reserved = skill * support * more / (1 + efficiency) / more_efficiency
    assert math.floor(reserved + 0.5) == pob
    text = FORMULAS["spirit"]["expanded"]
    assert "× More_Reservation / (1 + Reservation_Efficiency) / More_Efficiency)" in text
    assert "60 for each Curse" in text


def test_spirit_as_percentage_and_as_life():
    percentage = round(47.4 * 1.3 / 1.59 / 1.3, 2)  # a Companion with 162 Spirit in total
    assert percentage == 29.81 and math.ceil(162 * percentage / 100) == 49
    assert (100 + 50) * 0.66 / 1.10 == pytest.approx(90)  # Atziri's Communion, % of Life
    assert "0.66% of maximum Life per point of Spirit" in FORMULAS["spirit"]["expanded"]


def test_game_files_agree():
    path = GAME / "gameconstants" / "gameconstants.json"
    if not path.exists():
        pytest.skip("game data not present")
    data = json.loads(path.read_text(encoding="utf-8"))
    constants = data.get("constants") or data
    for name, scale in (("Freeze", 2.1), ("Electrocute", 1.7), ("Pin", 4.2), ("HeavyStun", 0.58)):
        assert constants[f"{name}DamageScale"]["scaled"] == pytest.approx(scale)
        assert constants[f"{name}ThresholdModifier"]["scaled"] == 500
    words = (GAME / "keywords" / "keywords.json").read_text(encoding="utf-8")
    assert "cannot build up Heavy Stun" in words
