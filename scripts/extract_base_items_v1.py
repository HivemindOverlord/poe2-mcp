#!/usr/bin/env python3
"""Extract PoE2 base item types from local .datc64 tables into canonical JSON.

Source of truth: the maintainer's licensed PoE2 install, extracted to
data/extracted/Data/balance/. No third-party data. The PoB2 clone's
src/Export/spec.lua was used ONLY to locate column offsets (oracle role).

Data flow:
    baseitemtypes.datc64  -- one row per base (Id, ItemClass, Name, tags...)
      + itemclasses / itemclasscategories  -> class id/name/category
      + tags                               -> tag ids
      + mods                               -> implicit mod ids
      + armourtypes / weapontypes / shieldtypes / attributerequirements
                                           -> per-base defence/weapon/block/req
    -> data/game/base_items/base_items.json + metadata.json
    -> consumed by FreshDataProvider (list_all_base_items / inspect_base_item)

BaseItemTypes layout (PoE2 1.0, row_size 365). 0.5 was 360 bytes; 1.0 only
APPENDED two columns (Int @360, Bool @364) -- every earlier offset is stable:
      0 Id (String)            8 ItemClass (Key)      24 Width (Int)
     28 Height (Int)          32 Name (String)        40 BaseType (String)
     48 DropLevel (Int)       68 ImplicitMods ([]Key) 104 Tags ([]Key)
    120 ModDomain (Enum)     184 IsCorrupted (Bool)   259 Unmodifiable (Bool)

Run:  python scripts/extract_base_items_v1.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "data" / "extracted" / "Data" / "balance"
OUT_DIR = PROJECT_ROOT / "data" / "game" / "base_items"

PATCH_VERSION = "1.0"
PATCH_NAME = "1.0 Full Release"
PATCH_RELEASED = "2026-12-11"

NULL_KEY = 0xFEFEFEFEFEFEFEFE
# 365 = 1.0; 360 = 0.5 (accepted so the script can diff against the 0.5 backup).
ACCEPTED_ROW_SIZES = {365, 360}

# Column offsets per table (bytes from row start).
BIT = {
    "id": 0,
    "item_class": 8,
    "width": 24,
    "height": 28,
    "name": 32,
    "base_type": 40,
    "drop_level": 48,
    "implicit_mods": 68,
    "tags": 104,
    "mod_domain": 120,
    "is_corrupted": 184,
    "unmodifiable": 259,
}


class Table:
    """Minimal .datc64 reader: fixed rows + variable-data section."""

    def __init__(self, name: str):
        path = SRC_DIR / f"{name}.datc64"
        if not path.exists():
            raise FileNotFoundError(f"Missing table {path}")
        self.name = name
        self.data = path.read_bytes()
        self.rows = struct.unpack_from("<I", self.data, 0)[0]
        self.var = self.data.find(b"\xbb" * 8)  # var-data base (pointer origin)
        self.width = (self.var - 4) // self.rows if self.rows else 0

    def _base(self, row: int) -> int:
        return 4 + row * self.width

    def i32(self, row: int, off: int) -> int:
        return struct.unpack_from("<i", self.data, self._base(row) + off)[0]

    def u8(self, row: int, off: int) -> int:
        return self.data[self._base(row) + off]

    def key(self, row: int, off: int) -> int | None:
        v = struct.unpack_from("<Q", self.data, self._base(row) + off)[0]
        return None if v == NULL_KEY else v

    def _string_at(self, ptr: int) -> str:
        p = self.var + ptr
        if ptr < 8 or p >= len(self.data):
            return ""
        end = p
        while end + 1 < len(self.data) and self.data[end : end + 2] != b"\x00\x00":
            end += 2
        try:
            return self.data[p:end].decode("utf-16-le")
        except UnicodeDecodeError:
            return ""

    def string(self, row: int, off: int) -> str:
        return self._string_at(struct.unpack_from("<Q", self.data, self._base(row) + off)[0])

    def key_list(self, row: int, off: int) -> list[int]:
        count, ptr = struct.unpack_from("<QQ", self.data, self._base(row) + off)
        if count == 0 or count > 10_000:
            return []
        start = self.var + ptr
        return [struct.unpack_from("<Q", self.data, start + 16 * i)[0] for i in range(count)]


def _strip_markup(text: str) -> str:
    """'[TowerShield|Tower Shield]' -> 'Tower Shield'; '[Bow]' -> 'Bow'."""
    return re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", text)


def _id_lookup(table: Table, off: int = 0) -> list[str]:
    return [table.string(r, off) for r in range(table.rows)]


def _per_base(table: Table, builder) -> dict[int, dict]:
    """Index a BaseItemType-keyed side table (column 0) by base row index."""
    out = {}
    for r in range(table.rows):
        k = table.key(r, 0)
        if k is not None:
            out[k] = builder(table, r)
    return out


def main() -> int:
    global SRC_DIR, OUT_DIR
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src-dir", type=Path, default=SRC_DIR, help="dir holding *.datc64")
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR, help="output dir")
    args = ap.parse_args()
    SRC_DIR, OUT_DIR = args.src_dir.resolve(), args.out_dir.resolve()

    bit = Table("baseitemtypes")
    if bit.width not in ACCEPTED_ROW_SIZES:
        print(
            f"ERROR: baseitemtypes row_size {bit.width} not in {sorted(ACCEPTED_ROW_SIZES)}; "
            "layout changed again - re-check spec offsets.",
            file=sys.stderr,
        )
        return 1

    classes = Table("itemclasses")
    categories = Table("itemclasscategories")
    cat_names = _id_lookup(categories, 8)
    class_info = []
    for r in range(classes.rows):
        cat = classes.key(r, 16)
        class_info.append(
            {
                "id": classes.string(r, 0),
                "name": classes.string(r, 8),
                "category": (
                    _strip_markup(cat_names[cat])
                    if cat is not None and cat < len(cat_names)
                    else None
                ),
            }
        )
    tag_ids = _id_lookup(Table("tags"))
    mod_ids = _id_lookup(Table("mods"))

    armour = _per_base(
        Table("armourtypes"),
        lambda t, r: {
            "armour": t.i32(r, 16),
            "evasion": t.i32(r, 20),
            "energy_shield": t.i32(r, 24),
            "movement_penalty": t.i32(r, 28),
            "ward": t.i32(r, 32),
        },
    )
    weapon = _per_base(
        Table("weapontypes"),
        lambda t, r: {
            "crit_chance": t.i32(r, 16) / 100.0,
            "attack_time_ms": t.i32(r, 36),
            "damage_min": t.i32(r, 40),
            "damage_max": t.i32(r, 44),
            "range": t.i32(r, 48),
            "reload_time_ms": t.i32(r, 52),
        },
    )
    shield = _per_base(Table("shieldtypes"), lambda t, r: {"block": t.i32(r, 16)})
    reqs = _per_base(
        Table("attributerequirements"),
        lambda t, r: {"str": t.i32(r, 16), "int": t.i32(r, 20), "dex": t.i32(r, 24)},
    )

    items = []
    dnt_skipped = 0
    for r in range(bit.rows):
        item_id = bit.string(r, BIT["id"])
        if not item_id:
            continue
        ck = bit.key(r, BIT["item_class"])
        cls = class_info[ck] if ck is not None and ck < len(class_info) else {}
        name = bit.string(r, BIT["name"])
        # Rows the game itself flags "[DNT]" (do-not-translate: internal, not
        # visible to players, e.g. scaled Incursion currency) stay out of the
        # player-facing dataset.
        if name.startswith("[DNT]"):
            dnt_skipped += 1
            continue
        rec = {
            "row_index": r,
            "id": item_id,
            "name": name or item_id.rsplit("/", 1)[-1],
            "item_class": cls.get("id"),
            "item_class_name": cls.get("name"),
            "item_class_category": cls.get("category"),
            "base_type": bit.string(r, BIT["base_type"]) or None,
            "width": bit.i32(r, BIT["width"]),
            "height": bit.i32(r, BIT["height"]),
            "drop_level": bit.i32(r, BIT["drop_level"]),
            "tags": [tag_ids[k] for k in bit.key_list(r, BIT["tags"]) if k < len(tag_ids)],
            "implicit_mods": [
                mod_ids[k] for k in bit.key_list(r, BIT["implicit_mods"]) if k < len(mod_ids)
            ],
            "mod_domain": bit.i32(r, BIT["mod_domain"]),
            "is_corrupted": bool(bit.u8(r, BIT["is_corrupted"])),
            "unmodifiable": bool(bit.u8(r, BIT["unmodifiable"])),
        }
        if r in armour:
            rec["armour"] = armour[r]
        if r in weapon:
            rec["weapon"] = weapon[r]
        if r in shield:
            rec["block"] = shield[r]["block"]
        if r in reqs:
            rec["requirements"] = reqs[r]
        items.append(rec)

    # Sanity gates: catch a silent offset slip before it ships.
    named = sum(1 for i in items if not i["id"].endswith(i["name"]))
    classed = sum(1 for i in items if i["item_class"])
    if named < len(items) * 0.5 or classed < len(items) * 0.9:
        print(
            f"ERROR: sanity gate failed (named={named}, classed={classed}, " f"total={len(items)})",
            file=sys.stderr,
        )
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    blob = json.dumps({"schema_version": 1, "base_items": items}, indent=1, ensure_ascii=False)
    (OUT_DIR / "base_items.json").write_text(blob, encoding="utf-8")

    class_counts = Counter(i["item_class"] for i in items)
    meta = {
        "dataset": "base_items",
        "filename": "base_items.json",
        "schema_version": 1,
        "patch_version": PATCH_VERSION,
        "patch_name": PATCH_NAME,
        "patch_released": PATCH_RELEASED,
        "extracted_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_dir": (
            SRC_DIR.relative_to(PROJECT_ROOT).as_posix()
            if SRC_DIR.is_relative_to(PROJECT_ROOT)
            else str(SRC_DIR)
        ),
        "source_tables": [
            "baseitemtypes",
            "itemclasses",
            "itemclasscategories",
            "tags",
            "mods",
            "armourtypes",
            "weapontypes",
            "shieldtypes",
            "attributerequirements",
        ],
        "extractor": "scripts/extract_base_items_v1.py",
        "baseitemtypes_row_size": bit.width,
        "record_count": len(items),
        "records_with_display_name": named,
        "item_class_count": len(class_counts),
        "item_class_counts": dict(sorted(class_counts.items(), key=lambda kv: str(kv[0]))),
        "schema_notes": [
            "Column offsets located via PoB2 spec.lua (oracle only); values read from local .datc64.",
            "1.0 baseitemtypes = 365 bytes (0.5 = 360): two trailing columns appended, earlier offsets unchanged.",
            "crit_chance is percent (raw/100). attack_time_ms is the weapon's base attack time.",
            "'name' falls back to the last Id path segment when the row has no display name.",
        ],
        "data_policy": "Extracted exclusively from the maintainer's licensed PoE2 install. No third-party wiki / scraped data.",
    }
    (OUT_DIR / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(
        f"Wrote {len(items)} base items ({named} with display names, "
        f"{len(class_counts)} item classes) -> {OUT_DIR}"
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
