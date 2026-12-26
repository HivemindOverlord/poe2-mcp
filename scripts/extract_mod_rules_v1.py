#!/usr/bin/env python3
"""Extract which item mods may sit together, and on what, from GAME FILES.

Data flow:
    balance/mods.datc64      Family @110   mods sharing a family exclude each other
                             Tags @190     tags a mod adds to its item (no_cold_spell_mods ...)
                             NodeType @668 radius-jewel mods (1 small, 2 notable passives)
    balance/modfamily, balance/tags        names for those keys
    metadata/items/**/*.it   tags each item type has, inherited through `extends`
    mods.json + .csd         the text the game shows for a mod
    -> data/game/mods/mod_rules.json
    -> src/item_mod_rules.py (get_available_mods, validate_item_mods, search_mods_by_stat)

The .it files need one extra extraction pass:
    bun_extract_file extract-files --regex <install> data/extracted "^metadata/items/.*\\.it$"

Run:  python scripts/extract_mod_rules_v1.py [--extracted DIR] [--items DIR]
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import extract_uniques_data as uniques  # noqa: E402

OUT_PATH = BASE_DIR / "data" / "game" / "mods" / "mod_rules.json"
PATCH_VERSION = "1.0"
MODS_ROW_SIZE = 693  # offsets below hold for this layout only

OFF_FAMILY = 110
OFF_TAGS = 190
OFF_NODE_TYPE = 668

# Prefix, suffix, corruption: the mods a player can put on an item.
TEXT_GENERATION_TYPES = (1, 2, 5)
RADIUS_JEWEL_PREFIX = {
    1: "Small Passive Skills in Radius also grant ",
    2: "Notable Passive Skills in Radius also grant ",
}


def key_list(table: "uniques.Dat", row: int, offset: int) -> List[int]:
    """Row indices held by a List<Key> column."""
    count, ptr = table.u64(row, offset), table.u64(row, offset + 8)
    if not 0 < count < 200:
        return []
    return [struct.unpack_from("<Q", table.data, table.var + ptr + 16 * i)[0] for i in range(count)]


def item_type_tags(root: Path) -> Dict[str, List[str]]:
    """{lower-case item type path: tags}, following `extends` in the .it files."""
    texts = {}
    for path in root.rglob("*.it"):
        raw = path.read_bytes()
        encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
        rel = path.relative_to(root).with_suffix("").as_posix().lower()
        texts[rel] = raw.decode(encoding)

    def resolve(name: str) -> List[str]:
        tags: List[str] = []
        for line in texts.get(name.lower(), "").splitlines():
            parent = re.search(r'extends "(.+)"', line)
            change = re.search(r'^\s*(remove_tag|tag) = "(.+)"', line)
            if parent:
                tags += resolve(parent[1])
            elif change and change[1] == "tag":
                tags.append(change[2])
            elif change and change[2] in tags:
                tags.remove(change[2])
        return tags

    return {name: sorted(set(resolve(name))) for name in sorted(texts)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--extracted", type=Path, default=BASE_DIR / "data" / "extracted")
    parser.add_argument("--items", type=Path, help="folder holding metadata/items/ (.it files)")
    args = parser.parse_args()
    items_root = args.items or args.extracted
    if not any((items_root / "metadata" / "items").rglob("*.it")):
        print(f"ERROR: no .it files under {items_root}; see the extraction pass in the docstring")
        return 1
    uniques.GAME_BALANCE = args.extracted / "Data" / "balance"
    uniques.STATDESC_DIR = args.extracted / "data" / "statdescriptions"

    mods, family_table, tag_table = (uniques.Dat(n) for n in ("mods", "modfamily", "tags"))
    if mods.width != MODS_ROW_SIZE:
        print(f"ERROR: mods.datc64 rows are {mods.width} bytes, expected {MODS_ROW_SIZE}")
        return 2
    renderer = uniques.ModRenderer()

    families: Dict[str, List[str]] = {}
    adds_tags: Dict[str, List[str]] = {}
    text: Dict[str, List[str]] = {}
    for row in range(mods.rows):
        mod_id = mods.string(row, 0)
        mod = renderer.mods.get(mod_id)
        if not mod or mod["generation_type"] not in TEXT_GENERATION_TYPES:
            continue
        names = [family_table.string(k, 0) for k in key_list(mods, row, OFF_FAMILY)]
        if names:
            families[mod_id] = names
        tags = [tag_table.string(k, 0) for k in key_list(mods, row, OFF_TAGS)]
        if tags:
            adds_tags[mod_id] = tags
        node_type = struct.unpack_from("<i", mods.data, 4 + row * mods.width + OFF_NODE_TYPE)[0]
        prefix = RADIUS_JEWEL_PREFIX.get(node_type, "")
        lines = [prefix + line for line in renderer.render(mod_id)]
        if lines:
            text[mod_id] = lines

    # Tags an implicit adds to its base ("Can roll Ring Modifiers")
    for row in range(mods.rows):
        mod_id = mods.string(row, 0)
        if mod_id in renderer.mods and renderer.mods[mod_id]["generation_type"] == 3:
            tags = [tag_table.string(k, 0) for k in key_list(mods, row, OFF_TAGS)]
            if tags:
                adds_tags[mod_id] = tags

    type_tags = item_type_tags(items_root)
    payload = {
        "metadata": {
            "source": "mods.datc64 Family @110, Tags @190, NodeType @668; "
            "metadata/items/**/*.it; text from the game's .csd stat descriptions",
            "patch_version": PATCH_VERSION,
            "families": "mods sharing a family cannot be on one item",
            "adds_tags": "tags a mod adds to the item it is on",
            "item_type_tags": "base_items.json base_type (lower case) -> tags",
            "text": "lines the game shows, with roll ranges",
        },
        "families": families,
        "adds_tags": adds_tags,
        "item_type_tags": type_tags,
        "text": text,
    }
    OUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    print(
        f"wrote {OUT_PATH.relative_to(BASE_DIR)}: {len(families):,} families, "
        f"{len(adds_tags):,} tag adders, {len(type_tags)} item types, {len(text):,} texts"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
