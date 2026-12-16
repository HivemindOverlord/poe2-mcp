#!/usr/bin/env python3
"""
Game constants extractor (1.0): the engine-wide tuning numbers GGG keeps in
gameconstants.datc64 (ailment durations, ailment chance multipliers, stun and
freeze scaling, deflection, culling thresholds, rage/darkness pools, ...).

Input:  data/extracted/Data/balance/gameconstants.datc64
Output: data/game/gameconstants/gameconstants.json

Layout (1.0, 257 rows x 16 bytes):
    @0  u64  Id      offset of a NUL-terminated UTF-16LE string, relative to
                     the 0xBB*8 data-section marker
    @8  i32  Value   raw integer
    @12 i32  Divisor the real value is Value / Divisor (1, 4, 10, 100, 1000
                     or 1000000 in 1.0; 0 is treated as 1)

Known-value anchors are checked on every run (BasePoisonDuration=4,
BaseIgniteDuration=5, BaseBleedingDuration=8, BasePercentDamageDeflected=40,
IgniteChanceMultiplier=20). The extractor refuses to write if the row width,
the anchors or Id uniqueness break, so a GGG column insert fails loudly
instead of producing a plausible-looking but wrong dataset.

Two 1.0 Ids carry a trailing space in the game file
("LineageSupportGemGoldPrice ", "HeadhunterSpecialCorruptionModBuffDurationMs ").
Constants are keyed by the stripped Id; the original is kept as ``raw_id``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE = PROJECT_ROOT / "data" / "extracted" / "Data" / "balance" / "gameconstants.datc64"
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "gameconstants" / "gameconstants.json"

DAT_MAGIC = b"\xbb" * 8
ROW_SIZE = 16
ROW_FORMAT = "<Qii"

COLUMNS = [
    {"name": "Id", "offset": 0, "type": "string (u64 offset into data section, UTF-16LE)"},
    {"name": "Value", "offset": 8, "type": "i32"},
    {"name": "Divisor", "offset": 12, "type": "i32 (scaled value = Value / Divisor)"},
]

# Values confirmed against the 1.0 client (see tests/test_ailment_constants_1_0.py
# and src/calculator/dot_calculator.py). Scaled values.
KNOWN_VALUES: Dict[str, float] = {
    "BasePoisonDuration": 4,
    "BaseIgniteDuration": 5,
    "BaseBleedingDuration": 8,
    "BasePercentDamageDeflected": 40,
    "IgniteChanceMultiplier": 20,
}


class LayoutError(ValueError):
    """The table no longer matches the 16-byte (Id, Value, Divisor) layout."""


def read_utf16(raw: bytes, data_start: int, offset: int) -> str:
    """Read a NUL-terminated UTF-16LE string at data_start + offset."""
    start = data_start + offset
    if offset < 0 or start >= len(raw):
        raise LayoutError(f"string offset {offset} points outside the data section")
    end = start
    while end + 1 < len(raw) and raw[end : end + 2] != b"\x00\x00":
        end += 2
    return raw[start:end].decode("utf-16le")


def parse_rows(raw: bytes) -> List[Tuple[str, int, int]]:
    """Return (raw_id, value, divisor) per row, validating the fixed-width geometry."""
    if len(raw) < 4:
        raise LayoutError("file too short for a row count")
    rows = struct.unpack("<I", raw[:4])[0]
    data_start = raw.find(DAT_MAGIC)
    if data_start < 0:
        raise LayoutError("no 0xBB*8 data-section marker")
    if data_start - 4 != rows * ROW_SIZE:
        width = (data_start - 4) / rows if rows else float("nan")
        raise LayoutError(
            f"expected {rows} rows x {ROW_SIZE} bytes before the data section, found "
            f"{data_start - 4} bytes ({width:.2f} per row) — the table layout changed"
        )
    out = []
    for r in range(rows):
        id_ptr, value, divisor = struct.unpack_from(ROW_FORMAT, raw, 4 + ROW_SIZE * r)
        out.append((read_utf16(raw, data_start, id_ptr), value, divisor))
    return out


def build_constants(rows: List[Tuple[str, int, int]]) -> Dict[str, Dict[str, Any]]:
    """Key rows by stripped Id; reject empty or duplicate Ids."""
    constants: Dict[str, Dict[str, Any]] = {}
    for raw_id, value, divisor in rows:
        cid = raw_id.strip()
        if not cid:
            raise LayoutError(f"empty Id (value={value}, divisor={divisor})")
        if cid in constants:
            raise LayoutError(f"duplicate Id {cid!r} — the Id column moved?")
        effective = divisor or 1
        scaled = value / effective
        entry: Dict[str, Any] = {
            "value": value,
            "divisor": divisor,
            "scaled": int(scaled) if scaled == int(scaled) else scaled,
        }
        if raw_id != cid:
            entry["raw_id"] = raw_id
        constants[cid] = entry
    return constants


def check_known_values(constants: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    """Raise LayoutError unless every anchor matches; return the anchors checked."""
    problems = []
    for cid, expected in KNOWN_VALUES.items():
        got = constants.get(cid, {}).get("scaled")
        if got != expected:
            problems.append(f"{cid}: expected {expected}, got {got}")
    if problems:
        raise LayoutError("known-value check failed: " + "; ".join(problems))
    return dict(KNOWN_VALUES)


def extract(raw: bytes, source_name: str = "gameconstants.datc64") -> Dict[str, Any]:
    rows = parse_rows(raw)
    constants = build_constants(rows)
    anchors = check_known_values(constants)
    divisors = sorted({d for _, _, d in rows})
    return {
        "metadata": {
            "source": source_name,
            "source_path": "data/extracted/Data/balance/gameconstants.datc64",
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "source_bytes": len(raw),
            "patch_version": "1.0",
            "extractor": "scripts/extract_gameconstants_v1.py",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "row_count": len(rows),
            "row_size": ROW_SIZE,
            "columns": COLUMNS,
            "divisors_seen": divisors,
            "known_value_checks": anchors,
            "note": (
                "scaled = value / divisor (divisor 0 treated as 1). Units are whatever "
                "the Id says (Ms = milliseconds, Permyriad = 1/10000, PerMinute ...); "
                "a few Ids pair a time with divisor 1000 to express seconds."
            ),
        },
        "constants": constants,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    args = parser.parse_args(argv)

    if not args.source.exists():
        print(f"Missing {args.source} — run the extraction pipeline first", file=sys.stderr)
        return 1
    try:
        result = extract(args.source.read_bytes(), args.source.name)
    except LayoutError as e:
        print(f"gameconstants layout check FAILED: {e}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    meta = result["metadata"]
    print(f"Wrote {len(result['constants'])} constants ({meta['row_count']} rows) to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
