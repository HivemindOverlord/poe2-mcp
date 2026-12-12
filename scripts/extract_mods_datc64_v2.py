#!/usr/bin/env python3
"""
Mods.datc64 extractor — rewritten 2026-05-30 to use the current mods_spec API.

Replaces the older scripts/extract_mods_datc64.py which imports symbols that
no longer exist in src/parsers/specifications/mods_spec.py (the spec was
refactored: STRING_POINTER_OFFSETS / STAT_SLOT_OFFSETS / CONSTANT_FIELDS /
EMPTY_STRING_SENTINEL / StatSlot / validate_constants are all gone; FIELD_OFFSETS,
STAT_KEY_OFFSETS, STAT_VALUE_OFFSETS, StatEntry, parse_mod_row are the current API).

Outputs (byte-identical copies):
  - data/game/mods/mods.json        (canonical, + data/game/mods/metadata.json)
  - data/poe2_mods_extracted.json   (legacy path; in publish_data_release CANONICAL_FILES)

Patch history: 0.5 grew the row 661 -> 677; 1.0 (2026-12-11) grew it 677 -> 693 by
INSERTING a List<Int> at offset 238. Stat1-4 (0..157) are layout-stable; Stat5/6
are read via mods_spec.parse_extended_stats(), which picks offsets by row size.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.specifications.mods_spec import (  # noqa: E402
    MOD_ROW_SIZE,
    mod_layout_offsets,
    parse_extended_stats,
    parse_mod_row,
    validate_stat_key,
)

MODS_FILE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "mods.datc64"
OUTPUT_FILE = PROJECT_ROOT / "data" / "poe2_mods_extracted.json"
GAME_OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "mods" / "mods.json"
METADATA_FILE = GAME_OUTPUT_FILE.parent / "metadata.json"

# Bump these when re-extracting for a new patch.
PATCH_VERSION = "1.0"
PATCH_NAME = "PoE2 1.0 full release"
PATCH_RELEASED = "2026-12-11"
PATCH_LABEL = f"PoE2 {PATCH_VERSION} ({PATCH_NAME})"

DAT_MAGIC = b"\xbb" * 8


def extract_utf16_null_terminated(data: bytes, offset: int, max_chars: int = 500) -> str:
    """Read a null-terminated UTF-16LE string starting at `offset` in `data`."""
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


def resolve_string(data: bytes, data_section_start: int, ptr: int) -> str:
    """Resolve a relative string pointer into a string from the data section."""
    if ptr == 0 or ptr == 0xFEFEFEFEFEFEFEFE:
        return ""
    abs_offset = data_section_start + ptr
    if abs_offset < 0 or abs_offset >= len(data):
        return ""
    return extract_utf16_null_terminated(data, abs_offset)


def write_metadata(
    raw: bytes,
    row_count: int,
    row_size: int,
    record_count: int,
    skipped: int,
    enriched_stats: int,
    extended_stats: int,
    counts: dict,
    extracted_at: str,
) -> None:
    """Write data/game/mods/metadata.json, preserving hand-curated schema notes."""
    prev = {}
    if METADATA_FILE.exists():
        try:
            prev = json.loads(METADATA_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prev = {}
    out_bytes = GAME_OUTPUT_FILE.read_bytes()
    meta = {
        "dataset": "mods",
        "filename": GAME_OUTPUT_FILE.name,
        "patch_version": PATCH_VERSION,
        "patch_name": PATCH_NAME,
        "patch_released": PATCH_RELEASED,
        "extracted_at": extracted_at,
        "extracted_by": prev.get(
            "extracted_by",
            "HivemindMinion (Claude Code) from HivemindOverlord's licensed PoE2 install",
        ),
        "source_file": "Bundles2/data/balance/mods.datc64",
        "source_bytes": len(raw),
        "source_row_count": row_count,
        "source_row_size": row_size,
        "extractor": "scripts/extract_mods_datc64_v2.py",
        "record_count": record_count,
        "skipped": skipped,
        "sha256": hashlib.sha256(out_bytes).hexdigest(),
        "bytes": len(out_bytes),
        "enriched_stat_entries": enriched_stats,
        "extended_stat_entries": extended_stats,
        "cross_reference_source": "data/game/stats/stats.json",
        "legacy_copy": "data/poe2_mods_extracted.json (byte-identical)",
        "generation_type_counts": counts,
        "schema_notes": prev.get("schema_notes", []),
        # Refreshed by hand / by extract_mod_spawn_tags.py runs; carried forward.
        "companion_files": prev.get("companion_files", {}),
        "data_policy": prev.get(
            "data_policy",
            "Extracted exclusively from the maintainer's licensed PoE2 install via the "
            "in-repo extraction pipeline. No third-party wiki / scraped data.",
        ),
    }
    METADATA_FILE.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"  wrote {METADATA_FILE}")


def main() -> int:
    if not MODS_FILE.exists():
        print(f"ERROR: {MODS_FILE} not found. Run scripts/extract_poe2_data.py first.")
        return 1

    print(f"Loading {MODS_FILE} ...")
    raw = MODS_FILE.read_bytes()
    print(f"  size: {len(raw):,} bytes")

    # Header: first 4 bytes = row count (UInt32)
    row_count = struct.unpack("<I", raw[0:4])[0]
    print(f"  row count (header): {row_count:,}")

    # Find magic separator
    sep_pos = raw.find(DAT_MAGIC)
    if sep_pos < 0:
        print(f"ERROR: magic separator {DAT_MAGIC.hex()} not found")
        return 2
    print(f"  magic separator at: 0x{sep_pos:08X}")

    # Row size is derived from (separator_pos - 4) / row_count
    row_size = (sep_pos - 4) // row_count
    print(f"  derived row size: {row_size} bytes (parser minimum {MOD_ROW_SIZE})")
    if not mod_layout_offsets(row_size):
        print(f"  WARNING: row size {row_size} has no verified late-column layout;")
        print(f"  Stat5/Stat6 will be omitted.")
    elif row_size > 693:
        print(f"  WARNING: row size {row_size} > 693 (1.0). Re-verify the layout in mods_spec.py.")

    # data_section_start = separator_pos (strings are addressed relative to here, including the 8-byte magic)
    data_section_start = sep_pos
    print(f"  data section starts at: 0x{data_section_start:08X}")

    # Load stat_key -> stat_id lookup from data/game/stats/stats.json (PR #70).
    # If available, we bake resolved stat_id strings inline into each mod's stats[]
    # entries so consumers don't need to load stats.json separately. Reduces I/O
    # at query time and makes mods.json self-describing for offline inspection.
    stat_lookup = {}
    stats_file = PROJECT_ROOT / "data" / "game" / "stats" / "stats.json"
    if stats_file.exists():
        try:
            stats_payload = json.loads(stats_file.read_text(encoding="utf-8"))
            stat_lookup = {e["row_index"]: e["stat_id"] for e in stats_payload.get("stats", [])}
            print(
                f"  cross-reference: loaded {len(stat_lookup):,} stat IDs from {stats_file.relative_to(PROJECT_ROOT)}"
            )
        except Exception as e:
            print(f"  cross-reference: failed to load stats ({e}); stat_ids will be omitted")
    else:
        print(f"  cross-reference: {stats_file} not found; stat_ids will be omitted")
    print()

    mods = []
    counts = {"PREFIX": 0, "SUFFIX": 0, "IMPLICIT": 0, "CORRUPTED": 0, "OTHER": 0}
    skipped = 0
    enriched_stats = 0  # count of stat entries we resolved to a stat_id
    extended_stats = 0  # Stat5/Stat6 entries emitted
    bad_stat_keys = 0  # stat keys outside the stats table -> misalignment signal
    stat_max_index = max(stat_lookup) if stat_lookup else 10**9

    for idx in range(row_count):
        offset = 4 + (idx * row_size)
        row_data = raw[offset : offset + row_size]  # full row; extended parsers need it
        if len(row_data) < MOD_ROW_SIZE:
            skipped += 1
            continue
        try:
            rec = parse_mod_row(row_data, row_index=idx)
        except Exception as e:
            skipped += 1
            continue

        mod_id = resolve_string(raw, data_section_start, rec.mod_id_ptr)
        display_name = resolve_string(raw, data_section_start, rec.name_ptr)

        gen_name = rec.generation_type_name
        counts[gen_name] = counts.get(gen_name, 0) + 1

        stat_entries = []
        # Stat1-4 always emitted (fixed slots); Stat5/6 only when populated,
        # tagged with an explicit "slot" so position never has to be inferred.
        slots = [(None, s) for s in rec.stats]
        slots += [(n, s) for n, s in zip((5, 6), parse_extended_stats(row_data)) if not s.is_empty]
        for slot, s in slots:
            if not validate_stat_key(s.stat_key, stat_max_index):
                bad_stat_keys += 1
            entry = {
                "stat_key": s.stat_key,
                "stat_key_high": s.stat_key_high,
                "min_value": s.min_value,
                "max_value": s.max_value,
                "is_empty": s.is_empty,
            }
            if slot is not None:
                entry["slot"] = slot
                extended_stats += 1
            if not s.is_empty and stat_lookup and s.stat_key in stat_lookup:
                entry["stat_id"] = stat_lookup[s.stat_key]
                enriched_stats += 1
            stat_entries.append(entry)

        mods.append(
            {
                "row_index": rec.row_index,
                "mod_id": mod_id,
                "display_name": display_name,
                "level_requirement": rec.level_requirement,
                "domain": rec.domain,
                "generation_type": rec.generation_type,
                "generation_type_name": gen_name,
                "hash": rec.hash_value,
                "type_key": rec.type_key,
                "stats": stat_entries,
                "active_stat_count": sum(1 for _, s in slots if not s.is_empty),
            }
        )

    print(f"Parsed {len(mods):,} mods (skipped {skipped})")
    for k, v in counts.items():
        print(f"  {k:<10s} {v:>6,}")
    if stat_lookup:
        print(f"  enriched stat entries with stat_id: {enriched_stats:,}")
    print(f"  Stat5/Stat6 entries: {extended_stats:,}")
    print(f"  out-of-range stat keys: {bad_stat_keys:,} (non-zero => misaligned layout)")
    if bad_stat_keys:
        print("ERROR: stat keys point outside stats.datc64 — layout is misaligned. Aborting.")
        return 3

    payload = {
        "metadata": {
            "source": str(MODS_FILE.relative_to(PROJECT_ROOT)),
            "source_bytes": len(raw),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "row_count": row_count,
            "row_size": row_size,
            "parsed_count": len(mods),
            "skipped": skipped,
            "generation_type_counts": counts,
            "extractor": "scripts/extract_mods_datc64_v2.py",
            "patch": PATCH_LABEL,
        },
        "mods": mods,
    }

    print(f"\nWriting {OUTPUT_FILE} ...")
    OUTPUT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    out_size = OUTPUT_FILE.stat().st_size
    print(f"  output size: {out_size:,} bytes ({out_size / (1024*1024):.1f} MB)")
    GAME_OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(OUTPUT_FILE, GAME_OUTPUT_FILE)
    print(f"  copied -> {GAME_OUTPUT_FILE}")
    write_metadata(
        raw,
        row_count,
        row_size,
        len(mods),
        skipped,
        enriched_stats,
        extended_stats,
        counts,
        payload["metadata"]["extracted_at"],
    )
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
