"""
Ailment numbers in the knowledge base must match 1.0 gameconstants.datc64.

Before this check the ignite entry said 25% chance per 100% of ailment
threshold (the data says IgniteChanceMultiplier=20) and chill/shock listed
the on-player durations (2s/4s) as the base, while enemies get
BaseChillDuration=8 / BaseShockDuration=8.

Rows are 16 bytes: u64 offset of the Id string in the data section, then
i32 value and i32 divisor. Skips when the extracted table is absent (it is
gitignored game data).
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TABLE = PROJECT_ROOT / "data" / "extracted" / "Data" / "balance" / "gameconstants.datc64"
pytestmark = pytest.mark.skipif(not TABLE.exists(), reason="gameconstants.datc64 not extracted")


def _constants() -> dict:
    raw = TABLE.read_bytes()
    rows = struct.unpack("<I", raw[:4])[0]
    data = raw.find(b"\xbb" * 8)
    assert (data - 4) == rows * 16, "gameconstants row layout changed"
    out = {}
    for r in range(rows):
        offset, value, divisor = struct.unpack("<Qii", raw[4 + 16 * r : 20 + 16 * r])
        start = end = data + offset
        while raw[end : end + 2] != b"\x00\x00":
            end += 2
        out[raw[start:end].decode("utf-16le")] = value / (divisor or 1)
    return out


@pytest.fixture(scope="module")
def consts():
    return _constants()


@pytest.fixture(scope="module")
def kb():
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

    return PoE2MechanicsKnowledgeBase()


def test_ignite_chance_multiplier(kb, consts):
    mult = int(consts["IgniteChanceMultiplier"])
    entry = kb.get_mechanic("ignite")
    assert f"Ignite Chance = {mult}% x" in entry.calculation_formula
    assert f"x {mult}%" in entry.how_it_works
    assert "25%" not in entry.how_it_works + entry.calculation_formula


def test_shock_chance_multiplier(kb, consts):
    mult = int(consts["ShockChanceMultiplier"])
    assert f"{mult}% x" in kb.get_mechanic("shock").calculation_formula


@pytest.mark.parametrize(
    "mechanic,enemy_key,player_key",
    [
        ("chill", "BaseChillDuration", "BaseChillDurationPlayer"),
        ("shock", "BaseShockDuration", "BaseShockDurationPlayer"),
    ],
)
def test_durations_enemy_and_player(kb, consts, mechanic, enemy_key, player_key):
    enemy, player = int(consts[enemy_key]), int(consts[player_key])
    text = kb.get_mechanic(mechanic).how_it_works
    assert f"{enemy} seconds on enemies, {player} seconds on players" in text


def test_freeze_duration(kb, consts):
    seconds = int(consts["FreezeDuration"])
    assert f"{seconds} seconds" in kb.get_mechanic("freeze").calculation_formula
