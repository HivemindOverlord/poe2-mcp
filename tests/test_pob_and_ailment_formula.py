"""
get_formula('ailment') said nothing about how many Ailments are active, about
'deals damage faster', or that the strongest of many counts. Followed literally
on real 1.0 builds, Ignite came out at half and Poison at 7% of PoB (medians).

Rows: headless PoB 0.28.1 (commit 60e8e7c4b); only the formula's inputs are kept.
"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULAS


def _follow_the_text(low, high, crit, bonus, n, base, increased, more, faster, taken, maximum=1):
    """The steps of the 'ailment' entry."""
    roll, crit_share = 0.5, crit
    if n > maximum:
        roll = (n - (maximum - 1) / 2) / (n + 1)
        crit_share = 1 - (1 - crit) ** (n / maximum)
    hit = (low + (high - low) * roll) * (1 + crit_share * bonus)
    return hit * base * (1 + increased) * more * taken * faster * min(n, maximum)


@pytest.mark.parametrize(
    "inputs, pob",
    [
        # Bleeding, faster damage
        (
            dict(
                low=50450,
                high=289639,
                crit=0.075,
                bonus=1,
                n=2.33,
                base=0.3,
                increased=3.79,
                more=10.98,
                faster=1.52,
                taken=1,
            ),
            6091378,
        ),
        # Ignite, many hits per duration
        (
            dict(
                low=239658,
                high=444091,
                crit=0.1024,
                bonus=1.16,
                n=6.974,
                base=0.2,
                increased=0.0,
                more=1,
                faster=1,
                taken=0.5,
            ),
            67536,
        ),
        # Poison, several at once
        (
            dict(
                low=5764,
                high=49906,
                crit=0.065,
                bonus=1,
                n=8.127,
                base=0.2,
                increased=3.37,
                more=2.2,
                faster=2.14,
                taken=2.256,
                maximum=5,
            ),
            1812971,
        ),
        # Ignite that deals damage faster
        (
            dict(
                low=107860,
                high=161764,
                crit=0.08,
                bonus=1.18,
                n=3.62,
                base=0.2,
                increased=3.33,
                more=1.52,
                faster=2.36,
                taken=1.6,
            ),
            975401,
        ),
        # Poison below its maximum
        (
            dict(
                low=31121,
                high=55627,
                crit=0.05,
                bonus=1.31,
                n=3.233,
                base=0.2,
                increased=2.97,
                more=2.6,
                faster=1.1,
                taken=1.845,
                maximum=8,
            ),
            625940,
        ),
    ],
)
def test_ailment_dps_matches_pob(inputs, pob):
    assert _follow_the_text(**inputs) == pytest.approx(pob, rel=0.02)


def test_the_entry_names_every_step():
    entry = FORMULAS["ailment"]
    assert entry["formula"].endswith("× Faster × Active")
    for step in (
        "Active      = how many deal damage at the same time = min(N, Max)",
        "Max = 1 by default",
        "N   = Hits_Per_Second × Hit_Chance × Ailment_Chance × Duration",
        "Roll       = (N - (Max - 1) / 2) / (N + 1)",
        "Crit_Share = 1 - (1 - Crit_Chance)^(N / Max)",
    ):
        assert step in entry["expanded"], step


def test_ignite_chance_adds_up_over_hits():
    assert "ADDED UP over all hits of the last 8 s" in FORMULAS["ailment"]["expanded"]
