"""
gameconstants dataset: extractor (synthetic bytes) and loader (tracked JSON).

Hermetic: the extractor tests build a fake .datc64 in memory, and the loader
tests read the git-tracked data/game/gameconstants/gameconstants.json.
"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.game_constants import DEFAULT_PATH, GameConstants  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "extract_gameconstants_v1", PROJECT_ROOT / "scripts" / "extract_gameconstants_v1.py"
)
extractor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(extractor)

ANCHOR_ROWS = [
    ("BasePoisonDuration", 4, 1),
    ("BaseIgniteDuration", 5, 1),
    ("BaseBleedingDuration", 8, 1),
    ("BasePercentDamageDeflected", 40, 1),
    ("IgniteChanceMultiplier", 20, 1),
]


def build_table(rows, row_size: int = 16) -> bytes:
    """Fake gameconstants.datc64: count, fixed rows, 0xBB*8, UTF-16LE strings."""
    data = bytearray(b"\xbb" * 8)
    fixed = bytearray()
    for cid, value, divisor in rows:
        offset = len(data)
        data += cid.encode("utf-16le") + b"\x00\x00"
        row = struct.pack("<Qii", offset, value, divisor)
        fixed += row + b"\x00" * (row_size - len(row))
    return struct.pack("<I", len(rows)) + bytes(fixed) + bytes(data)


# --- extractor ---------------------------------------------------------------


def test_extract_synthetic_table():
    rows = ANCHOR_ROWS + [
        ("MonsterAccuracyImprovement", 260, 100),
        ("ZeroDivisor", 7, 0),
        ("Trailing ", 9091, 1),
    ]
    result = extractor.extract(build_table(rows))
    meta, consts = result["metadata"], result["constants"]
    assert meta["row_count"] == len(rows)
    assert meta["row_size"] == 16
    assert [c["name"] for c in meta["columns"]] == ["Id", "Value", "Divisor"]
    assert consts["MonsterAccuracyImprovement"] == {"value": 260, "divisor": 100, "scaled": 2.6}
    assert consts["ZeroDivisor"]["scaled"] == 7
    assert consts["Trailing"]["raw_id"] == "Trailing "
    assert "raw_id" not in consts["BasePoisonDuration"]


def test_extract_rejects_wider_rows():
    with pytest.raises(extractor.LayoutError, match="layout changed"):
        extractor.extract(build_table(ANCHOR_ROWS, row_size=20))


def test_extract_rejects_missing_marker():
    raw = build_table(ANCHOR_ROWS).replace(b"\xbb" * 8, b"\x00" * 8)
    with pytest.raises(extractor.LayoutError, match="marker"):
        extractor.extract(raw)


def test_extract_rejects_wrong_known_value():
    rows = [r if r[0] != "BasePoisonDuration" else (r[0], 2, 1) for r in ANCHOR_ROWS]
    with pytest.raises(extractor.LayoutError, match="BasePoisonDuration"):
        extractor.extract(build_table(rows))


def test_extract_rejects_duplicate_ids():
    with pytest.raises(extractor.LayoutError, match="duplicate"):
        extractor.extract(build_table(ANCHOR_ROWS + [("BaseIgniteDuration ", 5, 1)]))


def test_main_writes_json(tmp_path):
    src = tmp_path / "gameconstants.datc64"
    out = tmp_path / "out" / "gameconstants.json"
    src.write_bytes(build_table(ANCHOR_ROWS))
    assert extractor.main(["--source", str(src), "--output", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["metadata"]["row_count"] == 5


def test_main_fails_loudly_on_layout_change(tmp_path):
    src = tmp_path / "gameconstants.datc64"
    out = tmp_path / "gameconstants.json"
    src.write_bytes(build_table(ANCHOR_ROWS, row_size=24))
    assert extractor.main(["--source", str(src), "--output", str(out)]) == 2
    assert not out.exists()


# --- loader over the tracked dataset -------------------------------------------


@pytest.fixture(scope="module")
def constants() -> GameConstants:
    assert DEFAULT_PATH.exists(), "tracked gameconstants.json missing"
    return GameConstants()


def test_tracked_dataset_shape(constants):
    meta = constants.metadata
    assert meta["source"] == "gameconstants.datc64"
    assert meta["row_size"] == 16
    assert meta["row_count"] == len(constants.ids()) == 257


@pytest.mark.parametrize(
    "cid,expected",
    [
        ("BasePoisonDuration", 4),
        ("BaseIgniteDuration", 5),
        ("BaseBleedingDuration", 8),
        ("BasePercentDamageDeflected", 40),
        ("IgniteChanceMultiplier", 20),
        ("ShockChanceMultiplier", 25),
        ("BaseChillDuration", 8),
        ("BaseShockDuration", 8),
        ("PoisonHitDamagePercentPerMinute", 1200),
        ("BleedingHitDamagePercentPerMinute", 1800),
        ("FreezeDuration", 4),
        ("MonsterAccuracyImprovement", 2.6),
    ],
)
def test_tracked_known_values(constants, cid, expected):
    assert constants.scaled(cid) == pytest.approx(expected)


def test_raw_and_row_access(constants):
    assert constants.raw("FreezeDuration") == 4000
    row = constants.get("FreezeDuration")
    assert row["divisor"] == 1000 and row["scaled"] == 4


def test_lookup_strips_whitespace(constants):
    assert constants.scaled("LineageSupportGemGoldPrice ") == constants.scaled(
        "LineageSupportGemGoldPrice"
    )


def test_missing_id_returns_default(constants):
    assert constants.get("NoSuchConstant") is None
    assert constants.get("NoSuchConstant", {"x": 1}) == {"x": 1}
    assert constants.scaled("NoSuchConstant", 3) == 3
    assert constants.raw("") is None


def test_module_helpers():
    from src.data.game_constants import get_constant, get_scaled_constant

    assert get_scaled_constant("BasePoisonDuration") == 4
    assert get_constant("BasePercentDamageDeflected")["value"] == 40
    assert get_constant("NoSuchConstant", "fallback") == "fallback"


def test_missing_file_degrades(tmp_path):
    gc = GameConstants(tmp_path / "nope.json")
    assert not gc.available
    assert gc.scaled("BasePoisonDuration", 4) == 4


def test_corrupt_file_degrades(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert GameConstants(bad).get("BasePoisonDuration") is None
