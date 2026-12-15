#!/usr/bin/env python3
"""
Stats.datc64 extractor - written 2026-05-30 using the proven mods-v2 pointer
pattern (data_section_start = magic_pos, pointers absolute from there).

Output: data/game/stats/stats.json

A {row_index: stat_id} mapping that lets downstream code resolve the stat
references found in mods.datc64 (Stat1..4 keys), passiveskills.datc64 (per-node
stat refs), and grantedeffectstatsets.datc64 (gem stat sets).

This was previously being loaded as a side-effect inside
scripts/extract_support_gem_effects.py - this script promotes it to a
first-class dataset under the data/game/ layout.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATS_FILE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "stats.datc64"
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "stats" / "stats.json"
METADATA_FILE = OUTPUT_FILE.parent / "metadata.json"

# Bump these when re-extracting for a new patch.
PATCH_VERSION = "1.0"
PATCH_NAME = "PoE2 1.0 full release"
PATCH_RELEASED = "2026-12-11"
PATCH_LABEL = f"PoE2 {PATCH_VERSION} ({PATCH_NAME})"

DAT_MAGIC = b"\xbb" * 8


def read_utf16(data: bytes, offset: int, max_chars: int = 300) -> str:
    if offset <= 0 or offset >= len(data):
        return ""
    end = offset
    for _ in range(max_chars):
        if end + 1 >= len(data):
            break
        if data[end] == 0 and data[end + 1] == 0:
            break
        end += 2
    try:
        return data[offset:end].decode("utf-16-le", errors="replace")
    except Exception:
        return ""


def write_metadata(
    raw: bytes, row_count: int, row_size: int, record_count: int, empty: int, extracted_at: str
) -> None:
    """Write data/game/stats/metadata.json, preserving hand-curated note lists."""
    prev = {}
    if METADATA_FILE.exists():
        try:
            prev = json.loads(METADATA_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prev = {}
    out_bytes = OUTPUT_FILE.read_bytes()
    meta = {
        "dataset": "stats",
        "filename": OUTPUT_FILE.name,
        "patch_version": PATCH_VERSION,
        "patch_name": PATCH_NAME,
        "patch_released": PATCH_RELEASED,
        "extracted_at": extracted_at,
        "extracted_by": prev.get(
            "extracted_by",
            "HivemindMinion (Claude Code) from HivemindOverlord's licensed PoE2 install",
        ),
        "source_file": "Bundles2/data/balance/stats.datc64",
        "source_bytes": len(raw),
        "source_row_count": row_count,
        "source_row_size": row_size,
        "extractor": "scripts/extract_stats_v2.py",
        "record_count": record_count,
        "empty_stat_ids": empty,
        "sha256": hashlib.sha256(out_bytes).hexdigest(),
        "bytes": len(out_bytes),
        "schema_notes": prev.get("schema_notes", []),
        "downstream_usage": prev.get("downstream_usage", []),
        "data_policy": prev.get(
            "data_policy",
            "Extracted exclusively from the maintainer's licensed PoE2 install via the "
            "in-repo extraction pipeline. No third-party wiki / scraped data.",
        ),
    }
    METADATA_FILE.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"  wrote {METADATA_FILE}")


def main() -> int:
    if not STATS_FILE.exists():
        print(f"ERROR: {STATS_FILE} not found. Run scripts/extract_poe2_data.py first.")
        return 1

    print(f"Loading {STATS_FILE} ...")
    raw = STATS_FILE.read_bytes()
    row_count = struct.unpack("<I", raw[0:4])[0]
    magic_pos = raw.find(DAT_MAGIC)
    if magic_pos < 0:
        print(f"ERROR: magic separator not found")
        return 2
    row_size = (magic_pos - 4) // row_count
    print(f"  size={len(raw):,}  rows={row_count:,}  row_size={row_size}  magic=0x{magic_pos:08X}")

    stats = []
    empty = 0
    for i in range(row_count):
        row_offset = 4 + i * row_size
        # Offset 0: 8-byte pointer to stat ID string
        id_ptr = struct.unpack("<Q", raw[row_offset : row_offset + 8])[0]
        stat_id = read_utf16(raw, magic_pos + id_ptr)
        if not stat_id:
            empty += 1
            stats.append({"row_index": i, "stat_id": ""})
            continue
        stats.append({"row_index": i, "stat_id": stat_id})

    print(f"  parsed {len(stats):,} rows  (empty stat_id: {empty})")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "metadata": {
            "source": str(STATS_FILE.relative_to(PROJECT_ROOT)),
            "source_bytes": len(raw),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "row_count": row_count,
            "row_size": row_size,
            "parsed_count": len(stats),
            "empty_stat_ids": empty,
            "extractor": "scripts/extract_stats_v2.py",
            "patch": PATCH_LABEL,
            "description": "Canonical stat ID table for cross-referencing mod/passive/gem stat_key fields.",
        },
        "stats": stats,
    }
    OUTPUT_FILE.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    out_size = OUTPUT_FILE.stat().st_size
    print(f"  wrote {OUTPUT_FILE} ({out_size:,} bytes, {out_size / (1024*1024):.1f} MB)")
    write_metadata(raw, row_count, row_size, len(stats), empty, payload["metadata"]["extracted_at"])

    print("\n  Sample (first 10 non-empty):")
    shown = 0
    for s in stats:
        if s["stat_id"]:
            print(f"    [{s['row_index']:>5}] {s['stat_id']}")
            shown += 1
            if shown >= 10:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
