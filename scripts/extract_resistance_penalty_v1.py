#!/usr/bin/env python3
"""
Elemental resistance penalty extractor (1.0): the per-area-level penalty the
game applies to the player's Fire, Cold and Lightning resistances.

The Resistances keyword popup says "Your Elemental Resistances are lowered as
you progress through the game"; this table holds the actual numbers.

Input:  data/extracted/data/balance/resistancepenaltyperarealevel.datc64
Output: data/game/resistance_penalty/resistance_penalty.json

Layout (1.0, 100 rows x 8 bytes): @0 int32 AreaLevel (1..100), @4 int32
penalty in percent (0 or negative). No string data.

Usage:
    python scripts/extract_resistance_penalty_v1.py [--source PATH] [--output PATH]
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TABLE_NAME = "resistancepenaltyperarealevel.datc64"
SOURCE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / TABLE_NAME
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "resistance_penalty" / "resistance_penalty.json"

DAT_MAGIC = b"\xbb" * 8
ROW_SIZE = 8


def read_rows(raw: bytes) -> list:
    """Return [(area_level, penalty), ...] in table order, checking the layout."""
    rows = struct.unpack("<I", raw[:4])[0]
    data_start = raw.find(DAT_MAGIC)
    if data_start < 0 or (data_start - 4) != rows * ROW_SIZE:
        raise ValueError(
            f"{TABLE_NAME}: expected {rows} rows x {ROW_SIZE} bytes before the data "
            f"section, found {data_start - 4} bytes; the table layout changed"
        )
    out = []
    for r in range(rows):
        area_level, penalty = struct.unpack_from("<ii", raw, 4 + ROW_SIZE * r)
        if not 1 <= area_level <= 200 or not -100 <= penalty <= 0:
            raise ValueError(
                f"{TABLE_NAME} row {r}: implausible values area_level={area_level}, "
                f"penalty={penalty}; the column layout changed"
            )
        out.append((area_level, penalty))
    return out


def steps_from(rows: list) -> list:
    """Collapse per-level rows into the levels where the penalty changes."""
    steps = []
    for area_level, penalty in sorted(rows):
        if not steps or steps[-1]["penalty"] != penalty:
            steps.append({"from_area_level": area_level, "penalty": penalty})
    return steps


def extract(source: Path) -> dict:
    rows = read_rows(source.read_bytes())
    return {
        "metadata": {
            "source": TABLE_NAME,
            "patch_version": "1.0",
            "extractor": "scripts/extract_resistance_penalty_v1.py",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "row_count": len(rows),
            "applies_to": ["fire", "cold", "lightning"],
            "note": (
                "Penalty (percent) to the player's elemental resistances by area level. "
                "Chaos resistance is not an elemental resistance and is not lowered "
                "(keywordpopups.datc64 'Resistances')."
            ),
        },
        "steps": steps_from(rows),
        "by_area_level": {str(level): penalty for level, penalty in rows},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    args = parser.parse_args()

    if not args.source.exists():
        print(f"Missing {args.source}; run the extraction pipeline first", file=sys.stderr)
        return 1
    result = extract(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    steps = ", ".join(f"{s['penalty']}% from {s['from_area_level']}" for s in result["steps"])
    print(f"Wrote {result['metadata']['row_count']} rows to {args.output}: {steps}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
