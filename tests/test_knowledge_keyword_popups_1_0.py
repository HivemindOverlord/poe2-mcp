"""
Hand-authored knowledge entries must agree with the 1.0 in-game keyword text.

keywordpopups.datc64 holds GGG's own definition of each bracketed game term.
Comparing it with src/knowledge found entries carried over from PoE1 or from
guesses:
- Culling Strike: a flat 10% checked after the hit (game: 35/20/10/5% by
  rarity, checked before the hit).
- Recoup: over 4 seconds (game: 8).
- Charges: inherent per-charge bonuses lasting 10 seconds (game: no
  inherent benefit, 15 seconds).
- Fortify: stacking damage reduction (game: a Block and Stun Threshold buff).
- Rage: 50 maximum, increased damage (game: 30 maximum, 1% MORE per Rage).
- Penetration: down to -200% (game: 0% floor).
- Curses: 60% less on bosses (game: 15/30/50% less on Magic/Rare/Unique).
- Presence: ~40 units, fixed (game: 4 metres, Presence Area modifiers).
- Leech: unlimited parallel instances (game: one instance at a time).
- Taunt, Blind, Withered, Resolute Technique: wrong numbers or effects.

The knowledge-base tests always run. The table tests check the quoted game
text is still what the extracted 1.0 table says; they skip when the table is
absent (it is gitignored game data).
"""

from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.knowledge.formulas import FORMULAS  # noqa: E402
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase  # noqa: E402

TABLE = PROJECT_ROOT / "data" / "extracted" / "Data" / "balance" / "keywordpopups.datc64"
ROW = 72


@pytest.fixture(scope="module")
def kb():
    return PoE2MechanicsKnowledgeBase()


def _text(mechanic) -> str:
    parts = [
        mechanic.short_description,
        mechanic.detailed_explanation,
        mechanic.how_it_works,
        mechanic.calculation_formula or "",
        " ".join(mechanic.examples),
        " ".join(f"{q} {a}" for q, a in mechanic.common_questions.items()),
        " ".join(mechanic.important_notes),
    ]
    return re.sub(r"\s+", " ", " ".join(parts))


# --- knowledge base -------------------------------------------------------


def test_culling_strike_thresholds_by_rarity(kb):
    text = _text(kb.get_mechanic("culling_strike"))
    for value in ("35%", "20%", "10%", "5%"):
        assert value in text
    assert "before the hit's damage" in text
    assert "Instantly kills enemies below 10% life" not in text


def test_recoup_is_eight_seconds(kb):
    text = _text(kb.get_mechanic("recoup"))
    assert "8 seconds" in text
    assert "over 4 seconds" not in text


@pytest.mark.parametrize("key", ["endurance_charges", "frenzy_charges", "power_charges"])
def test_charges_have_no_inherent_bonus(kb, key):
    text = _text(kb.get_mechanic(key))
    assert "no inherent benefit" in text.lower()
    assert "15 seconds" in text
    assert "10 seconds" not in text
    assert "4% physical damage reduction" not in text.lower()


def test_charges_formula_has_no_per_charge_bonus():
    charges = FORMULAS["charges"]
    blob = " ".join(str(v) for v in charges.values())
    assert "do not grant any inherent benefits" in blob
    assert "15 seconds" in blob
    assert "Physical Damage Reduction per charge" not in blob
    assert "reference_table" not in charges


def test_fortify_is_block_and_stun_buff(kb):
    text = _text(kb.get_mechanic("fortify"))
    assert "+50% to maximum Block Chance" in text
    assert "doubles your Stun Threshold" in text
    assert "20 stacks" not in text


def test_rage_values(kb):
    text = _text(kb.get_mechanic("rage"))
    assert "1% more Attack damage per" in text
    assert "30 maximum" in text
    assert "0.2 seconds" in text
    assert "50 Rage" not in text


def test_penetration_floor_is_zero(kb):
    text = _text(kb.get_mechanic("penetration"))
    assert "minimum of 0%" in text
    assert "-200%" not in text


def test_curse_effect_by_rarity(kb):
    text = _text(kb.get_mechanic("curses"))
    assert "50% on Unique" in text or "50% less Curse effect on Unique" in text
    assert "60%" not in text


def test_presence_radius(kb):
    text = _text(kb.get_mechanic("presence"))
    assert "4 metre" in text
    assert "Presence Area" in text
    assert "~40 units" not in text


def test_leech_single_instance(kb):
    text = _text(kb.get_mechanic("leech"))
    assert "single" in text and "instance" in text
    assert "40,000" in text
    assert "unlimited instances" not in text


def test_taunt_blind_wither(kb):
    taunt = _text(kb.get_mechanic("taunt"))
    assert "10% less damage" in taunt and "3 seconds" in taunt
    blind = _text(kb.get_mechanic("blind"))
    assert "20% less Accuracy Rating and Evasion Rating" in blind
    wither = _text(kb.get_mechanic("wither"))
    assert "5% increased Damage Over Time" in wither and "10" in wither


def test_resolute_technique_in_accuracy(kb):
    text = _text(kb.get_mechanic("accuracy"))
    assert "Accuracy Rating is Doubled" in text
    assert "always hit, never crit" not in text
    assert "9 metres" in text


# --- game table ------------------------------------------------------------


def _popups() -> dict:
    raw = TABLE.read_bytes()
    rows = struct.unpack("<I", raw[:4])[0]
    data = raw.find(b"\xbb" * 8)
    assert data - 4 == rows * ROW, "keywordpopups row layout changed"

    def read(offset: int) -> str:
        start = end = data + offset
        while raw[end : end + 2] != b"\x00\x00":
            end += 2
        return raw[start:end].decode("utf-16le")

    out = {}
    for r in range(rows):
        base = 4 + r * ROW
        id_off, _term, def_off = struct.unpack("<QQQ", raw[base : base + 24])
        text = re.sub(r"\[[^|\]]*\|([^\]]*)\]", r"\1", read(def_off))
        text = re.sub(r"\[([^\]]*)\]", r"\1", text)
        out[read(id_off)] = re.sub(r"\s+", " ", text)
    return out


@pytest.fixture(scope="module")
def popups():
    if not TABLE.exists():
        pytest.skip("keywordpopups.datc64 not extracted")
    return _popups()


@pytest.mark.parametrize(
    "keyword,phrases",
    [
        (
            "CullingStrike",
            ["35% or below", "Magic enemies are instead killed at 20%", "before the damage"],
        ),
        ("Recoup", ["over 8 seconds"]),
        ("Charges", ["do not grant any inherent benefits", "15 seconds", "up to 3"]),
        ("Fortified", ["+50% to maximum Block Chance", "doubles your Stun Threshold"]),
        ("Rage", ["1% more Attack damage per 1 Rage", "30 maximum Rage", "every 0.2 seconds"]),
        ("Penetration", ["minimum of 0%"]),
        ("Curse", ["50% less Curse effect on Unique"]),
        ("Presence", ["4 metre radius"]),
        ("LifeLeech", ["single instance", "40,000"]),
        ("Taunt", ["10% less damage", "3 seconds"]),
        ("Blind", ["20% less Accuracy Rating and Evasion Rating"]),
        ("Withered", ["5% increased Damage Over Time Taken", "10 times"]),
    ],
)
def test_game_text_still_says(popups, keyword, phrases):
    text = popups[keyword]
    for phrase in phrases:
        assert phrase in text, f"{keyword}: {phrase!r} not in {text!r}"
