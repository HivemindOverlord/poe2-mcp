"""
FRESH GAME DATA EXTRACTOR - December 12, 2025
Extracts data directly from .datc64 game files with corrected pointer handling.
Single Source of Truth - No PoB dependency.
"""

import json
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional

EXTRACTED_DATA_PATH = Path("data/extracted/data")
OUTPUT_PATH = Path("data/fresh_gamedata")


class Datc64Parser:
    """Parser for .datc64 binary files with corrected pointer handling."""

    POINTER_CORRECTION = 8  # All string pointers need -8 adjustment

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.content = filepath.read_bytes()
        self.row_count = struct.unpack("<I", self.content[:4])[0]

        bbbb = self.content.find(b"\xbb\xbb\xbb\xbb\xbb\xbb\xbb\xbb")
        self.bbbb_pos = bbbb
        self.row_size = (bbbb - 4) // self.row_count if self.row_count > 0 else 0
        self.data_section = self.content[bbbb + 8 :] if bbbb > 0 else b""

    def read_string(self, raw_ptr: int) -> str:
        """Read UTF-16LE string from data section with pointer correction."""
        corrected = raw_ptr - self.POINTER_CORRECTION
        if corrected < 0 or corrected >= len(self.data_section):
            return ""

        end = corrected
        while end < len(self.data_section) - 1:
            if self.data_section[end] == 0 and self.data_section[end + 1] == 0:
                break
            end += 2

        if end > corrected:
            try:
                return self.data_section[corrected:end].decode("utf-16-le", errors="ignore")
            except:
                pass
        return ""

    def read_row(self, row_idx: int) -> bytes:
        """Get raw bytes for a row."""
        if row_idx >= self.row_count:
            return b""
        offset = 4 + (row_idx * self.row_size)
        return self.content[offset : offset + self.row_size]

    def read_int32(self, row: bytes, offset: int) -> int:
        """Read 4-byte signed integer from row."""
        if offset + 4 > len(row):
            return 0
        return struct.unpack("<i", row[offset : offset + 4])[0]

    def read_uint32(self, row: bytes, offset: int) -> int:
        """Read 4-byte unsigned integer from row."""
        if offset + 4 > len(row):
            return 0
        return struct.unpack("<I", row[offset : offset + 4])[0]

    def read_int64(self, row: bytes, offset: int) -> int:
        """Read 8-byte integer from row."""
        if offset + 8 > len(row):
            return 0
        return struct.unpack("<Q", row[offset : offset + 8])[0]

    def read_float(self, row: bytes, offset: int) -> float:
        """Read 4-byte float from row."""
        if offset + 4 > len(row):
            return 0.0
        return struct.unpack("<f", row[offset : offset + 4])[0]

    def read_bool(self, row: bytes, offset: int) -> bool:
        """Read 1-byte boolean from row."""
        if offset >= len(row):
            return False
        return row[offset] != 0


def extract_passive_skills() -> List[Dict[str, Any]]:
    """Extract passive skill data from passiveskills.datc64."""
    filepath = EXTRACTED_DATA_PATH / "passiveskills.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return []

    parser = Datc64Parser(filepath)
    print(f"Parsing passiveskills: {parser.row_count} rows, {parser.row_size} bytes/row")

    # Field offsets (reverse engineered)
    # Offset 0: Id string pointer (8 bytes)
    # Offset 8: Icon_DDSFile pointer (8 bytes)
    # Offset 16: PassiveSkillGraphId (4 bytes)
    # Offset 50: Name string pointer (8 bytes)
    # Various flags/stats in between

    passives = []
    for i in range(parser.row_count):
        row = parser.read_row(i)

        # Read key fields
        id_ptr = parser.read_int64(row, 0)
        icon_ptr = parser.read_int64(row, 8)
        graph_id = parser.read_int32(row, 16)
        name_ptr = parser.read_int64(row, 50)

        # Read flags (reverse engineered Dec 12, 2025)
        # Offset 74 = is_keystone, Offset 75 = is_notable
        is_keystone = row[74] == 1 if len(row) > 74 else False
        is_notable = row[75] == 1 if len(row) > 75 else False
        is_jewel_socket = False  # TODO: find correct offset
        is_ascendancy = False  # TODO: find correct offset

        # Read strings
        skill_id = parser.read_string(id_ptr)
        name = parser.read_string(name_ptr)
        icon = parser.read_string(icon_ptr)

        # Skip empty/invalid entries
        if not skill_id:
            continue

        passives.append(
            {
                "row_index": i,
                "id": skill_id,
                "name": name if name else skill_id,  # Fallback to ID if no name
                "graph_id": graph_id,
                "icon": icon,
                "is_keystone": is_keystone,
                "is_notable": is_notable,
                "is_jewel_socket": is_jewel_socket,
                "is_ascendancy_start": is_ascendancy,
            }
        )

    return passives


def extract_support_gems() -> List[Dict[str, Any]]:
    """Extract support gem data from supportgems.datc64 and related tables."""
    filepath = EXTRACTED_DATA_PATH / "supportgems.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return []

    parser = Datc64Parser(filepath)
    print(f"Parsing supportgems: {parser.row_count} rows, {parser.row_size} bytes/row")

    # Also need grantedeffects for more data
    ge_filepath = EXTRACTED_DATA_PATH / "grantedeffects.datc64"
    ge_parser = Datc64Parser(ge_filepath) if ge_filepath.exists() else None

    supports = []
    for i in range(parser.row_count):
        row = parser.read_row(i)

        # Read basic fields
        id_ptr = parser.read_int64(row, 0)
        skill_id = parser.read_string(id_ptr)

        if not skill_id or skill_id.startswith("\x00") or "Art/" in skill_id:
            continue

        # The support gem table links to grantedeffects for actual stats
        supports.append(
            {
                "row_index": i,
                "id": skill_id,
                "name": skill_id.replace("Support", "").replace("Player", "").strip(),
            }
        )

    return supports


def extract_stats() -> Dict[int, str]:
    """Extract stat ID to description mapping from stats.datc64."""
    filepath = EXTRACTED_DATA_PATH / "stats.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return {}

    parser = Datc64Parser(filepath)
    print(f"Parsing stats: {parser.row_count} rows, {parser.row_size} bytes/row")

    stats = {}
    for i in range(parser.row_count):
        row = parser.read_row(i)

        # First field is usually the stat ID string
        id_ptr = parser.read_int64(row, 0)
        stat_id = parser.read_string(id_ptr)

        if stat_id:
            stats[i] = stat_id

    return stats


def extract_active_skills() -> List[Dict[str, Any]]:
    """Extract active skill data from activeskills.datc64."""
    filepath = EXTRACTED_DATA_PATH / "activeskills.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return []

    parser = Datc64Parser(filepath)
    print(f"Parsing activeskills: {parser.row_count} rows, {parser.row_size} bytes/row")

    skills = []
    for i in range(parser.row_count):
        row = parser.read_row(i)

        # Read fields
        id_ptr = parser.read_int64(row, 0)
        name_ptr = parser.read_int64(row, 8)
        desc_ptr = parser.read_int64(row, 16) if len(row) > 24 else 0

        skill_id = parser.read_string(id_ptr)
        name = parser.read_string(name_ptr)
        description = parser.read_string(desc_ptr)

        if not skill_id:
            continue

        skills.append(
            {
                "row_index": i,
                "id": skill_id,
                "name": name if name else skill_id,
                "description": description[:500] if description else "",
            }
        )

    return skills


def extract_granted_effects() -> List[Dict[str, Any]]:
    """Extract granted effects (skill definitions) from grantedeffects.datc64."""
    filepath = EXTRACTED_DATA_PATH / "grantedeffects.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return []

    parser = Datc64Parser(filepath)
    print(f"Parsing grantedeffects: {parser.row_count} rows, {parser.row_size} bytes/row")

    # Known field offsets (reverse engineered)
    # Offset 0: Id string pointer
    # Offset 8: IsSupport bool
    # Offset 75: CastTime (ms)

    effects = []
    for i in range(parser.row_count):
        row = parser.read_row(i)

        id_ptr = parser.read_int64(row, 0)
        skill_id = parser.read_string(id_ptr)

        is_support = parser.read_bool(row, 8)
        cast_time = parser.read_int32(row, 75) if len(row) > 79 else 0

        if not skill_id:
            continue

        effects.append(
            {
                "row_index": i,
                "id": skill_id,
                "is_support": is_support,
                "cast_time_ms": cast_time if 0 < cast_time < 10000 else None,
            }
        )

    return effects


def extract_base_item_types() -> List[Dict[str, Any]]:
    """Extract base item data from baseitemtypes.datc64."""
    filepath = EXTRACTED_DATA_PATH / "baseitemtypes.datc64"
    if not filepath.exists():
        print(f"ERROR: {filepath} not found")
        return []

    parser = Datc64Parser(filepath)
    print(f"Parsing baseitemtypes: {parser.row_count} rows, {parser.row_size} bytes/row")

    items = []
    for i in range(parser.row_count):
        row = parser.read_row(i)

        id_ptr = parser.read_int64(row, 0)
        name_ptr = parser.read_int64(row, 32)  # Name@32; @8 is ItemClass key

        item_id = parser.read_string(id_ptr)
        name = parser.read_string(name_ptr)

        if not item_id:
            continue

        items.append(
            {
                "row_index": i,
                "id": item_id,
                "name": name if name else item_id,
            }
        )

    return items


def main():
    """Run all extractors and save to JSON."""
    OUTPUT_PATH.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("FRESH GAME DATA EXTRACTION - Single Source of Truth")
    print("=" * 70)
    print()

    # Extract passive skills
    print("[1/6] Extracting passive skills...")
    passives = extract_passive_skills()
    with open(OUTPUT_PATH / "passive_skills.json", "w", encoding="utf-8") as f:
        json.dump(passives, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(passives)} passive skills")

    # Show sample with names
    named_passives = [p for p in passives if p["name"] and p["name"] != p["id"]]
    print(f"  Passives with display names: {len(named_passives)}")
    print("  Sample named passives:")
    for p in named_passives[:10]:
        print(f"    {p['id']}: {p['name']}")

    # Extract active skills
    print("\n[2/6] Extracting active skills...")
    skills = extract_active_skills()
    with open(OUTPUT_PATH / "active_skills.json", "w", encoding="utf-8") as f:
        json.dump(skills, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(skills)} active skills")

    # Extract support gems
    print("\n[3/6] Extracting support gems...")
    supports = extract_support_gems()
    with open(OUTPUT_PATH / "support_gems.json", "w", encoding="utf-8") as f:
        json.dump(supports, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(supports)} support gem entries")

    # Extract granted effects
    print("\n[4/6] Extracting granted effects...")
    effects = extract_granted_effects()
    with open(OUTPUT_PATH / "granted_effects.json", "w", encoding="utf-8") as f:
        json.dump(effects, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(effects)} granted effects")

    # Extract stats
    print("\n[5/6] Extracting stat definitions...")
    stats = extract_stats()
    with open(OUTPUT_PATH / "stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(stats)} stat definitions")

    # Extract base items
    print("\n[6/6] Extracting base item types...")
    items = extract_base_item_types()
    with open(OUTPUT_PATH / "base_items.json", "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
    print(f"  Extracted {len(items)} base item types")

    print()
    print("=" * 70)
    print("EXTRACTION COMPLETE")
    print(f"Output directory: {OUTPUT_PATH}")
    print("=" * 70)


if __name__ == "__main__":
    main()
