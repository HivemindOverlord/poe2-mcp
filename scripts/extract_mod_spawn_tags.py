#!/usr/bin/env python3
"""
Mod SpawnTags extractor (item-class eligibility) — 2026-06-16.

Closes field-report Bug 3: `get_available_mods` / `list_all_mods` could not
filter mods by item base type ("what PREFIX mods roll on a Wand?"). The
mod->item-class link lives in the mods.datc64 SpawnTags list (a list of Tag
keys at row offset 158), which the main mods extractor never parsed.

This is a MAINTAINER-ONLY extraction step. It reads:
  - data/extracted/data/balance/mods.datc64  (raw, licensed install)
  - the Tags table (tag row index -> tag Id name)

...and writes a small, decoupled runtime file:
  - data/game/mods/spawn_tags.json  =  { metadata, spawn_tags: {mod_id: [tags]} }

Kept separate from the 19 MB mods.json so it can be regenerated/inspected
cheaply and consumed on its own by the MCP handler. Only mods with at least one
spawn tag are emitted (monster/garbage rows are dropped).

Tag source: the raw tags.datc64 if present, else the SQLite mirror
(data/poe2_datc64.db `tags` table). Both decode tag Id strings cleanly.

Weights (1.0 update, 2026-12-12): the parallel values list is SpawnWeight, the
LAST Mods column (0.5: offset 661, 1.0: 677) — not the empty List<Int> right
after SpawnTags. Client values are 0/1 flags. `spawn_tags` now holds only tags
with weight > 0 (true eligibility; e.g. the trailing ('default', 0) entry and
explicit per-slot exclusions are dropped). The full ordered (tag, weight) pairs
are kept in `spawn_weights` for transparency. If a layout has no SpawnWeight
column, falls back to plain membership.
"""

from __future__ import annotations

import json
import sqlite3
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.specifications.mods_spec import (  # noqa: E402
    MOD_ROW_SIZE,
    parse_mod_row,
    parse_spawn_tag_indices,
    parse_spawn_weights,
)

MODS_FILE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "mods.datc64"
# 1.0 extraction places tags under balance/ alongside mods; keep the legacy flat
# path as a fallback. NEVER fall back to a tag table from a different patch than
# mods.datc64 — Tags row indices are reshuffled between patches.
TAGS_DATC64_CANDIDATES = [
    PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "tags.datc64",
    PROJECT_ROOT / "data" / "extracted" / "data" / "tags.datc64",
]

# Bump when re-extracting for a new patch.
PATCH_LABEL = "PoE2 1.0 (full release)"
DB_FILE = PROJECT_ROOT / "data" / "poe2_datc64.db"
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "mods" / "spawn_tags.json"

DAT_MAGIC = b"\xbb" * 8


def _clean(s: str) -> str:
    """Drop the non-printable / high-surrogate noise the datc64 string decode
    leaves in some Id fields, keeping the ASCII tag identifier."""
    if not isinstance(s, str):
        return ""
    return "".join(ch for ch in s if ch.isprintable() and ord(ch) < 0x2000)


def load_tag_names() -> dict[int, str]:
    """row_index -> tag Id. Prefer the raw tags.datc64, fall back to the DB."""
    for tags_file in TAGS_DATC64_CANDIDATES:
        if tags_file.exists():
            names = _load_tags_from_datc64(tags_file)
            if names:
                print(f"  tags: {len(names):,} from {tags_file.relative_to(PROJECT_ROOT)}")
                return names
    if DB_FILE.exists():
        names = _load_tags_from_db(DB_FILE)
        print(f"  tags: {len(names):,} from {DB_FILE.relative_to(PROJECT_ROOT)} (mirror)")
        return names
    print("  ERROR: no tag source (neither tags.datc64 nor poe2_datc64.db present)")
    return {}


def _load_tags_from_datc64(path: Path) -> dict[int, str]:
    raw = path.read_bytes()
    row_count = struct.unpack("<I", raw[0:4])[0]
    sep = raw.find(DAT_MAGIC)
    if sep < 0:
        return {}
    row_size = (sep - 4) // row_count
    dss = sep
    out: dict[int, str] = {}
    for idx in range(row_count):
        off = 4 + idx * row_size
        ptr = struct.unpack("<Q", raw[off : off + 8])[0]
        if ptr in (0, 0xFEFEFEFEFEFEFEFE):
            continue
        a = dss + ptr
        if a >= len(raw):
            continue
        e = a
        while e + 1 < len(raw) and not (raw[e] == 0 and raw[e + 1] == 0):
            e += 2
        out[idx] = _clean(raw[a:e].decode("utf-16-le", errors="replace"))
    return out


def _load_tags_from_db(path: Path) -> dict[int, str]:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute("SELECT row_index, data FROM tags")
    out: dict[int, str] = {}
    for r in cur.fetchall():
        try:
            d = json.loads(r["data"])
        except (json.JSONDecodeError, TypeError):
            continue
        name = _clean(d.get("Id") or "")
        if name:
            out[r["row_index"]] = name
    con.close()
    return out


def resolve_string(data: bytes, data_section_start: int, ptr: int) -> str:
    if ptr in (0, 0xFEFEFEFEFEFEFEFE):
        return ""
    a = data_section_start + ptr
    if a < 0 or a >= len(data):
        return ""
    e = a
    while e + 1 < len(data) and not (data[e] == 0 and data[e + 1] == 0):
        e += 2
    return data[a:e].decode("utf-16-le", errors="replace")


def main() -> int:
    if not MODS_FILE.exists():
        print(f"ERROR: {MODS_FILE} not found. Run scripts/extract_poe2_data.py first.")
        return 1

    print(f"Loading {MODS_FILE} ...")
    raw = MODS_FILE.read_bytes()
    row_count = struct.unpack("<I", raw[0:4])[0]
    sep = raw.find(DAT_MAGIC)
    if sep < 0:
        print("ERROR: magic separator not found")
        return 2
    row_size = (sep - 4) // row_count
    dss = sep
    print(f"  rows={row_count:,} row_size={row_size} data_section=0x{dss:x}")

    tag_names = load_tag_names()
    if not tag_names:
        return 3
    print()

    spawn_tags: dict[str, list[str]] = {}
    spawn_weights: dict[str, list[list]] = {}
    weight_mismatch = 0  # SpawnWeight count != SpawnTags count -> layout drift
    zero_weight_dropped = 0
    emitted = 0
    no_tags = 0
    unresolved = 0
    for idx in range(row_count):
        off = 4 + idx * row_size
        row_data = raw[off : off + row_size]  # full row: SpawnWeight is the last column
        if len(row_data) < MOD_ROW_SIZE:
            continue
        try:
            rec = parse_mod_row(row_data, row_index=idx)
        except Exception:
            continue
        mod_id = resolve_string(raw, dss, rec.mod_id_ptr)
        if not mod_id:
            continue
        indices = parse_spawn_tag_indices(row_data, raw, dss)
        if not indices:
            no_tags += 1
            continue
        weights = parse_spawn_weights(row_data, raw, dss)
        if weights is not None and len(weights) != len(indices):
            weight_mismatch += 1
            weights = None
        names = []
        pairs = []
        for j, ti in enumerate(indices):
            name = tag_names.get(ti)
            if not name:
                unresolved += 1
                continue
            w = weights[j] if weights is not None else None
            pairs.append([name, w])
            if w is not None and w <= 0:
                zero_weight_dropped += 1
                continue
            names.append(name)
        if weights is not None and pairs:
            spawn_weights[mod_id] = pairs
        if names:
            # Preserve order, drop dupes.
            seen = set()
            ordered = [n for n in names if not (n in seen or seen.add(n))]
            spawn_tags[mod_id] = ordered
            emitted += 1

    print(
        f"Emitted spawn_tags for {emitted:,} mods "
        f"({no_tags:,} had no spawn tags, {unresolved:,} unresolved tag refs)"
    )
    print(
        f"  zero-weight tag entries dropped: {zero_weight_dropped:,}; "
        f"weight/tag count mismatches: {weight_mismatch:,}"
    )
    if weight_mismatch:
        print("ERROR: SpawnWeight/SpawnTags count mismatch — Mods layout drifted. Aborting.")
        return 4

    payload = {
        "metadata": {
            "dataset": "mod_spawn_tags",
            "source": str(MODS_FILE.relative_to(PROJECT_ROOT)),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "row_count": row_count,
            "row_size": row_size,
            "mods_with_tags": emitted,
            "mods_with_weights": len(spawn_weights),
            "zero_weight_entries_dropped": zero_weight_dropped,
            "extractor": "scripts/extract_mod_spawn_tags.py",
            "spawn_tags_offset": 158,
            "spawn_weights_offset": row_size - 16,
            "patch": PATCH_LABEL,
            "notes": (
                "spawn_tags: {mod_id: [tag, ...]} = SpawnTags (offset 158) entries "
                "whose parallel SpawnWeight (last column) is > 0, i.e. the slots/"
                "contexts the mod can actually roll on. spawn_weights: {mod_id: "
                "[[tag, weight], ...]} = the full ordered pairs incl. weight-0 "
                "exclusions such as the trailing 'default'. Client weights are 0/1 "
                "flags, not server-side relative spawn weights."
            ),
        },
        "spawn_tags": spawn_tags,
        "spawn_weights": spawn_weights,
    }

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    out_size = OUTPUT_FILE.stat().st_size
    print(f"Wrote {OUTPUT_FILE.relative_to(PROJECT_ROOT)} " f"({out_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
