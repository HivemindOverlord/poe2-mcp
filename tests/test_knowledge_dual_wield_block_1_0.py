"""
Dual wielding and Block, per the 1.0 keyword popups (keywordpopups.datc64):

  "Dual Wielding does not confer any passive benefits, but many Attacks
  change their behaviour while Dual Wielding."
  "Blocking completely prevents the damage of an incoming Hit. You will
  still take any Stun from the Blocked hit."

The knowledge base used to claim 20% more attack speed and 20% base block
while dual wielding, and that blocked hits apply nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="module")
def kb():
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

    return PoE2MechanicsKnowledgeBase()


def _all_text(entry) -> str:
    parts = [
        entry.short_description,
        entry.detailed_explanation,
        entry.how_it_works,
        entry.calculation_formula or "",
        entry.changed_from_poe1 or "",
        *entry.examples,
        *entry.important_notes,
        *entry.common_questions.values(),
    ]
    return "\n".join(parts)


def test_no_dual_wield_attack_speed_bonus(kb):
    text = _all_text(kb.get_mechanic("attack speed"))
    assert "20% MORE attack speed" not in text
    assert "does not confer any passive benefits" in text


def test_no_dual_wield_block_and_stun_still_applies(kb):
    text = _all_text(kb.get_mechanic("block"))
    assert "dual wielding (20% base)" not in text.lower()
    assert "20% base block" not in text
    assert "still take any Stun" in text
