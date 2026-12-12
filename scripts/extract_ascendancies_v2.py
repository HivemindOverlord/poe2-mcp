#!/usr/bin/env python3
"""
Ascendancy class extractor — written 2026-05-30 using the proven mods-v2
pointer pattern (data_section_start = magic_pos, pointers absolute from there).

Replaces the older extract_ascendancy_passives.py which used the `ptr - 8` /
`data_section = content[bbbb+8:]` convention that produced 4-char-truncated
strings against 0.5's ascendancy.datc64.

Output: data/game/ascendancies/ascendancies.json

Patch 1.0 status (2026-12-12): still 37 rows / 165B; four former [DNT-UNUSED]
rows became the new Duelist (Master at Arms, Knight) and Shadow (Assassin,
Infiltrator) ascendancies -> 27 active.

Patch 0.5 status:
- 37 ascendancy class rows total
- Includes [DNT-UNUSED] PoE1-era rows (Marauder/Templar/Druid placeholder
  variants); active PoE2 ascendancies including the NEW 0.5 additions
  Martial Artist (Monk) and Spirit Walker (Huntress)
"""

from __future__ import annotations

import json
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASC_FILE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "ascendancy.datc64"
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "ascendancies" / "ascendancies.json"

DAT_MAGIC = b"\xbb" * 8


def read_utf16(data: bytes, offset: int, max_chars: int = 200) -> str:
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


def main() -> int:
    if not ASC_FILE.exists():
        print(f"ERROR: {ASC_FILE} not found")
        return 1

    raw = ASC_FILE.read_bytes()
    row_count = struct.unpack("<I", raw[0:4])[0]
    magic_pos = raw.find(DAT_MAGIC)
    row_size = (magic_pos - 4) // row_count
    print(
        f"  size: {len(raw):,}  rows: {row_count}  row_size: {row_size}  magic: 0x{magic_pos:08X}"
    )

    ascendancies = []
    for i in range(row_count):
        row_offset = 4 + i * row_size
        row = raw[row_offset : row_offset + row_size]

        # Offset 0: 8-byte pointer to ID string (e.g. "Marauder1")
        id_ptr = struct.unpack("<Q", row[0:8])[0]
        asc_id = read_utf16(raw, magic_pos + id_ptr)

        # Offset 44: 8-byte pointer to canonical display name string.
        # Verified 2026-05-30 across all 37 rows in 0.5's ascendancy.datc64 —
        # active PoE2 ascendancies (e.g. "Titan", "Spirit Walker", "Martial Artist")
        # and DNT-UNUSED placeholder rows ("[DNT-UNUSED] Bait Fisher") all map
        # cleanly. Previous heuristic-of-longest-string approach picked art-asset
        # paths or flavor descriptions instead.
        name_ptr = struct.unpack("<Q", row[44:52])[0]
        display_name = (
            read_utf16(raw, magic_pos + name_ptr) if 0 < name_ptr < len(raw) - magic_pos else ""
        )

        is_unused = display_name.startswith("[DNT-UNUSED]")

        # Derive base_class from the id prefix. Pattern: AlphaPrefix + digits + optional
        # lowercase suffix. Examples (verified against 0.5 ascendancy.datc64):
        #   Marauder1 -> Marauder       (DNT, PoE1 holdover)
        #   Warrior3  -> Warrior        (Smith of Kitava)
        #   Witch3b   -> Witch          (Abyssal Lich — variant suffix)
        #   Sorceress3 -> Sorceress     (Disciple of Varashta)
        #   Monk1     -> Monk           (Martial Artist — NEW in 0.5)
        # Promoting base_class onto every entry (was only in metadata.json's inline
        # active_ascendancies map) so AI callers can filter "Witch ascendancies" without
        # parsing the id prefix themselves.
        base_class_match = re.match(r"^([A-Za-z]+?)\d+[a-z]*$", asc_id) if asc_id else None
        base_class = base_class_match.group(1) if base_class_match else ""

        ascendancies.append(
            {
                "row_index": i,
                "id": asc_id,
                "display_name": display_name,
                "base_class": base_class,
                "is_unused": is_unused,
            }
        )

    active = [a for a in ascendancies if not a["is_unused"]]
    print(f"  total rows: {len(ascendancies)}  active (non-DNT): {len(active)}")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "metadata": {
            "source": str(ASC_FILE.relative_to(PROJECT_ROOT)),
            "source_bytes": len(raw),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "row_count": row_count,
            "row_size": row_size,
            "record_count": len(ascendancies),
            "active_count": len(active),
            "unused_count": len(ascendancies) - len(active),
            "extractor": "scripts/extract_ascendancies_v2.py",
            "patch": "PoE2 1.0 (Full Release, 2026-12-11)",
        },
        "ascendancies": ascendancies,
    }
    OUTPUT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"  wrote {OUTPUT_FILE} ({OUTPUT_FILE.stat().st_size:,} bytes)")

    print("\n  Sample (active only):")
    for a in active[:20]:
        print(f"    [{a['row_index']:>2}] id={a['id']:<25} display={a['display_name'][:40]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
