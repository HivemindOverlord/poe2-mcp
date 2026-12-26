#!/usr/bin/env python3
"""Extract what a base item's tooltip shows beyond its raw numbers, from GAME FILES.

Data flow:
    base_items.json                      implicit mod ids, drop level
      + mods.json + .csd                 implicit text, hidden elemental damage, mod level
      + iteminherentskills               skills granted by wands, staves, sceptres
      + itemexperienceperlevel           highest level of those skills
      + itemspirit                       spirit of sceptres
      + flasks, componentcharges         flask and charm recovery, duration, charges
      + utilityflaskbuffs, buffdefinitions   what a charm does
    -> data/game/base_items/base_item_details.json  -> src/base_item_view.py

Two rules follow Path of Building (src/Export/Scripts/bases.lua, commit
76a451c47, MIT), because the client has no table for them:
    * how hidden implicits split a weapon's damage into elements
    * the level requirement, from drop level and implicit mod level
Belts without a charm slot implicit get "Has (1-3) Charm Slot" there too.

Run after extract_base_items_v1.py and the mods extraction:
    python scripts/extract_base_item_details_v1.py [--extracted DIR]
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "scripts"))

import extract_uniques_data as uniques  # noqa: E402

BASES = BASE_DIR / "data" / "game" / "base_items" / "base_items.json"
OUT_PATH = BASE_DIR / "data" / "game" / "base_items" / "base_item_details.json"
PATCH_VERSION = "1.0"
ROW_SIZES = {
    "itemspirit": 20,
    "flasks": 80,
    "componentcharges": 24,
    "utilityflaskbuffs": 64,
    "iteminherentskills": 33,
    "itemexperienceperlevel": 28,
    "buffdefinitions": 367,
    "skillgems": 250,
}
ELEMENTS = ("fire", "cold", "lightning", "chaos")
HIDDEN_PART = re.compile(r"^local_weapon_implicit_hidden_%_base_damage_is_(\w+)$")
HIDDEN_ADDED = re.compile(r"^local_weapon_implicit_hidden_added_(minimum|maximum)_(\w+)_damage$")
BELT_CHARM_SLOTS = "BeltImplicitCharmSlots3"


def i32(table: "uniques.Dat", row: int, offset: int) -> int:
    return struct.unpack_from("<i", table.data, 4 + row * table.width + offset)[0]


def list_at(table: "uniques.Dat", row: int, offset: int, stride: int, fmt: str) -> List[int]:
    count, ptr = table.u64(row, offset), table.u64(row, offset + 8)
    if not 0 < count < 200:
        return []
    return [
        struct.unpack_from(fmt, table.data, table.var + ptr + stride * i)[0] for i in range(count)
    ]


def by_base(table: "uniques.Dat") -> Dict[int, int]:
    """{baseitemtypes row: row} for a table keyed by base item in column 0."""
    return {table.key(row, 0): row for row in range(table.rows)}


def weapon_damage(weapon: Dict[str, Any], mods: List[Dict[str, Any]]) -> Dict[str, List[int]]:
    """Damage per type, per PoB bases.lua; {} when the weapon is purely physical."""
    share: Counter = Counter()
    added: Dict[str, List[int]] = {}
    for mod in mods:
        for stat in mod["stats"]:
            stat_id = stat.get("stat_id") or ""
            part, flat = HIDDEN_PART.match(stat_id), HIDDEN_ADDED.match(stat_id)
            if part and part.group(1) in ELEMENTS:
                share[part.group(1)] += stat["min_value"]
            elif flat and flat.group(2) in ELEMENTS:
                pair = added.setdefault(flat.group(2), [0, 0])
                pair[flat.group(1) == "maximum"] += stat["min_value"]
    if not share and not added:
        return {}
    total = sum(share.values())
    low, high = weapon["damage_min"], weapon["damage_max"]
    damage: Dict[str, List[int]] = {}
    if total < 100:
        damage["physical"] = [low * (100 - total) // 100, high * (100 - total) // 100]
    for element in ELEMENTS:
        if share[element]:
            whole = max(total, 100)
            damage[element] = [low * share[element] // whole, high * share[element] // whole]
        if element in added:
            # Converted and added damage of one element add up. PoB writes the key
            # twice there and keeps only the last value (Runeforged Sturdy Crossbow).
            base = damage.get(element, [0, 0])
            damage[element] = [base[0] + added[element][0], base[1] + added[element][1]]
    return damage


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--extracted", type=Path, default=BASE_DIR / "data" / "extracted")
    args = parser.parse_args()
    uniques.GAME_BALANCE = args.extracted / "Data" / "balance"
    uniques.STATDESC_DIR = args.extracted / "Data" / "statdescriptions"

    tables = {name: uniques.Dat(name) for name in ROW_SIZES}
    for name, size in ROW_SIZES.items():
        if tables[name].width != size:
            print(f"ERROR: {name}.datc64 rows are {tables[name].width} bytes, not {size}")
            return 2
    renderer = uniques.ModRenderer()
    items = json.loads(BASES.read_text(encoding="utf-8"))["base_items"]

    spirit, flasks = by_base(tables["itemspirit"]), by_base(tables["flasks"])
    inherent = by_base(tables["iteminherentskills"])
    charges = {
        tables["componentcharges"].string(row, 0): row
        for row in range(tables["componentcharges"].rows)
    }
    levels = Counter(
        tables["itemexperienceperlevel"].key(row, 0)
        for row in range(tables["itemexperienceperlevel"].rows)
    )
    stat_ids = uniques.Dat("stats")
    buffs, buff_rows, gems = (
        tables["buffdefinitions"],
        tables["utilityflaskbuffs"],
        tables["skillgems"],
    )

    def charm_text(row: int) -> List[str]:
        stats: Dict[str, int] = {}
        for buff in list_at(tables["flasks"], row, 64, 16, "<Q"):
            definition = buff_rows.key(buff, 0)
            values = list_at(buff_rows, buff, 16, 4, "<i")
            granted = list_at(buffs, definition, 220, 16, "<Q")
            for stat, value in zip(granted, values):
                stats[stat_ids.string(stat, 0)] = value
            for stat in list_at(buffs, definition, 204, 16, "<Q"):
                stats[stat_ids.string(stat, 0)] = 1
        lines, _ = renderer.render_range(stats, stats)
        return [uniques.clean_markup(line).strip() for line in lines]

    details: Dict[str, Dict[str, Any]] = {}
    for item in items:
        row, rec = item["row_index"], {}
        mod_ids = list(item["implicit_mods"])
        if item["item_class"] == "Belt" and not any("CharmSlots" in m for m in mod_ids):
            mod_ids.insert(0, BELT_CHARM_SLOTS)
            rec["charm_slots_source"] = "PoB"
        mods = [renderer.mods[m] for m in mod_ids if m in renderer.mods]
        lines = [
            line
            for mod_id in sorted(mod_ids, key=renderer.stat_order)
            for line in renderer.render(mod_id)
        ]
        if row in inherent:
            skill_rows = list_at(tables["iteminherentskills"], inherent[row], 16, 16, "<Q")
            for gem in skill_rows:
                highest = 1 if gems.byte(gem, 61) == 1 else max(1, levels[gems.key(gem, 91)])
                level = f"Level (1-{highest}) " if highest > 1 else ""
                name = renderer.skill_names.get(gem)
                if name:
                    rec.setdefault("grants_skills", []).append(level + name)
            if tables["iteminherentskills"].byte(inherent[row], 32):
                rec["skills_reserve_nothing"] = True
        if lines:
            rec["implicits"] = lines
        if item.get("weapon"):
            damage = weapon_damage(item["weapon"], mods)
            if damage:
                rec["weapon_damage"] = damage
        if row in spirit:
            rec["spirit"] = i32(tables["itemspirit"], spirit[row], 16)
        is_flask = item["item_class"] in ("LifeFlask", "ManaFlask", "UtilityFlask")
        if row in flasks and is_flask:
            flask_row, charge_row = flasks[row], charges.get(item["id"])
            flask = {
                "life": i32(tables["flasks"], flask_row, 28),
                "mana": i32(tables["flasks"], flask_row, 32),
                "duration_s": i32(tables["flasks"], flask_row, 36) / 10,
            }
            if charge_row is not None:
                flask["charges_max"] = i32(tables["componentcharges"], charge_row, 8)
                flask["charges_per_use"] = i32(tables["componentcharges"], charge_row, 12)
            effect = charm_text(flask_row)
            if effect:
                flask["effect"] = effect
            rec["flask"] = {key: value for key, value in flask.items() if value}

        level = 1
        equipment = row in inherent or any(k in item for k in ("weapon", "armour", "requirements"))
        if item["drop_level"] > (2 if is_flask else 4) and (is_flask or equipment):
            level = item["drop_level"]
        for mod in mods:
            level = max(level, mod["level_requirement"] * 8 // 10)
        if level > 1:
            rec["level"] = level
        if rec:
            details[item["id"]] = rec

    payload = {
        "metadata": {
            "source": "base_items.json, mods.json, .csd and item tables (.datc64)",
            "patch_version": PATCH_VERSION,
            "per_pob": "weapon_damage split, level and belt charm slots follow PoB bases.lua "
            "(76a451c47); every value is from the game files",
        },
        "items": details,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT_PATH.relative_to(BASE_DIR)}: {len(details)} items; {dict(renderer.issues)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
