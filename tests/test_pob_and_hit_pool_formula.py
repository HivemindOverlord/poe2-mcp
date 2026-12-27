"""
get_formula('max hit') used to answer Life / (1 - reduction), without Energy
Shield. Following it for a Chaos Inoculation character gave a maximum hit of 3.

The numbers below come from headless PoB 0.28.1 (commit 60e8e7c4b), measured on
80 real 1.0 builds; only the totals are kept here.
"""

import math
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.calculator.defense_calculator import DefenseCalculator
from src.knowledge.formulas import FORMULAS, get_formula, get_formulas_by_category
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase


def _follow_the_text(life, es, ward, res, pen, armour=0, mana=0, mom=0.0, chaos=False):
    """The steps of the 'ehp' entry, exactly as written."""
    mana_part = min(mana, life * mom / (1 - mom)) if mom < 1 else mana
    pool = life + mana_part + (es / 2 if chaos else es) + ward
    if res > 0:
        res = max(res - pen, 0)
    q = pool / (1 - res / 100)
    return min((q + math.sqrt(q * q + 0.4 * armour * q)) / 2, 10 * q) if armour else q


@pytest.mark.parametrize(
    "inputs, pob",
    [
        # Chaos Inoculation: the pool is Energy Shield
        (dict(life=1, es=4508, ward=0, res=68, pen=3), 12883),
        # Life and Energy Shield
        (dict(life=1554, es=1053, ward=0, res=75, pen=3), 9311),
        # Chaos removes twice as much Energy Shield
        (dict(life=1554, es=1053, ward=0, res=11, pen=0, chaos=True), 2338),
        # Armour against Physical
        (dict(life=1396, es=0, ward=0, res=0, pen=0, armour=20524), 2528),
        # Armour that also applies to Fire
        (dict(life=1396, es=0, ward=0, res=75, pen=3, armour=12109), 5993),
        # Runic Ward
        (dict(life=1683, es=23, ward=310, res=75, pen=3), 7200),
        # Negative Resistance: Penetration changes nothing
        (dict(life=1267, es=283, ward=0, res=-9, pen=3), 1422),
        # Mind over Matter, partly
        (dict(life=801, es=1468, ward=0, res=0, pen=0, mana=980, mom=0.2), 2469),
        # Mind over Matter, all of it
        (dict(life=1585, es=0, ward=0, res=0, pen=0, mana=2867, mom=1), 4452),
    ],
)
def test_max_hit_matches_pob(inputs, pob):
    assert _follow_the_text(**inputs) == pytest.approx(pob, rel=0.02)


def test_the_entry_says_what_the_steps_do():
    text = str(FORMULAS["ehp"])
    assert "Life + Mana_Part + Energy_Shield + Runic_Ward" in text
    assert "Energy_Shield / 2" in text
    assert "(Q + sqrt(Q^2 + 0.4 × Armour × Q)) / 2, at most 10 × Q" in text
    assert "min(Mana, Life × MoM / (1 - MoM))" in text


def test_recharge_is_the_same_everywhere():
    per_second = DefenseCalculator().calculate_es_recharge(4000, 60, 25)
    assert per_second.recharge_per_second == pytest.approx(800)
    assert per_second.delay_seconds == pytest.approx(3.2)
    assert "800 per second after 3.2 seconds" in get_formula("energy shield")["example"]["result"]

    mechanic = str(vars(PoE2MechanicsKnowledgeBase().mechanics["energy_shield"]))
    assert "12.5%" in mechanic and "33.3%" not in mechanic


@pytest.mark.parametrize("rating, accuracy", [(5000, 1200), (756.7, 2114), (300, 2114)])
def test_deflection_text_matches_the_calculator(rating, accuracy):
    assert "150% × (1 - Accuracy / (Accuracy + 0.12 × Deflection_Rating))" in str(
        get_formula("deflect")
    )
    by_text = 150 * (1 - accuracy / (accuracy + 0.12 * rating))
    calculated = DefenseCalculator().calculate_deflect_chance(rating, accuracy)
    assert calculated.deflect_chance_percent == pytest.approx(by_text)


@pytest.mark.parametrize(
    "asked, name",
    [
        ("max hit", "Effective Hit Pool"),
        ("mind over matter", "Effective Hit Pool"),
        ("energy shield", "Energy Shield Recharge"),
        ("energy shield leech", "Leech"),
        ("deflection rating", "Deflection"),
    ],
)
def test_defence_questions_find_their_formula(asked, name):
    assert get_formula(asked).get("name", "").startswith(name)


@pytest.mark.parametrize("category", ["damage", "defense", "resources", "utility"])
def test_no_category_names_a_missing_formula(category):
    assert all(entry.get("name") for entry in get_formulas_by_category(category).values())


def test_thresholds_explain_chaos_inoculation():
    for key in ("stun", "ailment"):
        assert "With Chaos Inoculation" in FORMULAS[key]["expanded"]
