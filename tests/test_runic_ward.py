"""
Runic Ward, per the 1.0 game definition (keywordpopups.datc64):

  "If you take damage that would cause your Life to reach 0 while you have
  Runic Ward, you will drop to 1 Life and your Runic Ward will take the
  remaining damage. ... Runic Ward constantly regenerates at a default rate
  of 5% per second."

Locks the knowledge entry to that definition (it used to be a 0.5
placeholder, and "ward" used to describe PoE1 Expedition Ward) and checks
that the EHP calculator counts Ward in the pool a killing hit must get
through.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.calculator.ehp_calculator import (  # noqa: E402
    DamageType,
    DefensiveStats,
    EHPCalculator,
    ThreatProfile,
)
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase  # noqa: E402


@pytest.fixture(scope="module")
def kb():
    return PoE2MechanicsKnowledgeBase()


def test_entry_matches_game_definition(kb):
    entry = kb.get_mechanic("runic ward")
    assert entry is not None
    text = entry.detailed_explanation + entry.how_it_works
    assert "drop to 1 Life" in text
    assert "5% per second" in text
    assert "cannot be Culled" in text
    assert "PRELIMINARY" not in text and "PENDING" not in text


def test_ward_resolves_to_runic_ward(kb):
    """'ward' used to describe PoE1 Expedition Ward (break-and-restore)."""
    entry = kb.get_mechanic("ward")
    assert entry is not None and entry.name == "Runic Ward"


@pytest.mark.parametrize("damage_type", [DamageType.PHYSICAL, DamageType.FIRE, DamageType.CHAOS])
def test_raw_hp_includes_runic_ward(damage_type):
    calc = EHPCalculator()
    base = DefensiveStats(life=1000.0, energy_shield=400.0)
    warded = DefensiveStats(life=1000.0, energy_shield=400.0, runic_ward=600.0)
    threat = ThreatProfile(expected_hit_size=1000.0)
    raw_base = calc.calculate_ehp(base, damage_type, threat).raw_hp
    raw_warded = calc.calculate_ehp(warded, damage_type, threat).raw_hp
    assert raw_warded == pytest.approx(raw_base + 600.0)


def test_negative_runic_ward_rejected():
    with pytest.raises(ValueError):
        DefensiveStats(life=1000.0, runic_ward=-1.0)
