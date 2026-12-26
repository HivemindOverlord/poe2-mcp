"""
passiveskills.datc64 + passiveskillgraph.psg spec (PoE2 1.0, patched 2026-12-11).

passiveskills.datc64 — 1.0 layout (500-byte rows, 10,948 rows)
-----------------------------------------------------------------
Verified against the 1.0 extraction and reconciled with the PoB2 export
schema (``src/Export/spec.lua`` @ upstream dev, "1.0 Export" #2725), which
sums to exactly 500 bytes. Only the columns this repo consumes are pinned:

    @0    ref   Id                    (string)
    @8    ref   Icon                  (string, .dds path)
    @16   list  Stats                 (16B: u64 count + u64 offset -> Stats keys)
    @32   i32   Stat1 .. @44 Stat4    (values, positional with Stats)
    @48   u16   PassiveSkillNodeId    == poe.ninja / PSG / PoB node id
    @50   ref   Name                  (string)
    @58   list  ClassStart            (Characters keys)
    @74   bool  Keystone
    @75   bool  Notable
    @76   ref   FlavourText
    @84   bool  IsOnlyImage           (mastery art: drawn and linked, never allocatable)
    @101  bool  JewelSocket
    @102  key   Ascendancy            (16B: u64 row into ascendancy.datc64,
                                       0xFEFE.. = null)
    @118  bool  AscendancyStart
    @123  bool  IsMultipleChoice       (the player picks one of the linked option nodes)
    @124  bool  IsMultipleChoiceOption (one of those options, a tree node of its own)
    @119  i32   PassivePointsGranted
    @125  i32   Stat5
    @305  key   GrantedSkill          (-> skillgems.datc64 -> BaseItemType name)
    @321  i32   WeaponPointsGranted
    @327  list  ConstraintNode        (16B; 8-byte keys into this same table: every
                                       listed node must be allocated first)
    @343  key   AscendancyUnlock      (ascendancy those nodes belong to, or null)
    @403  i32   Stat6
    @407  i32   Stat7
    @419  key   VariantType           (-> passiveskillvarianttypes.datc64; set on
                                       multiple-choice nodes such as Implanted
                                       Gems / Brew Concoction. Unnamed in the PoB
                                       spec; identified 2026-12-15 by matching
                                       all 15 ascendancy choice nodes)

passiveskillvariants.datc64 (32-byte rows): @0 key Type -> passiveskillvarianttypes,
@16 key Variant -> passiveskills (one row per selectable option).

0.5 -> 1.0 layout change (487 -> 500 bytes):
  * REMOVED  ReminderTexts (list, 16B) that sat at @119 in 0.5. Every column
    after it moved 16 bytes left (0.5 Stat5 @141 -> 1.0 @125; Stat6/7
    @419/@423 -> @403/@407).
  * ADDED    7 trailing columns (+29B): QuestMultiChoice, DuelistMultiChoice,
    DuelistMultiChoice2 (bools), Coin (key), 2 unknown bools,
    QuestMultiChoiceObj (string).
  * Unchanged: everything at offsets < 119 (Id, Icon, Stats, Stat1-4, node
    id, Name, ClassStart, Keystone/Notable, Ascendancy, AscendancyStart) —
    so legacy readers that only touch @0/@50/@74/@75 keep working.

passiveskillgraph.psg — format v3 (unchanged 0.5 -> 1.0)
--------------------------------------------------------
    u16 version (=3) | 11 bytes header | u32 n + n*u64 class-root node ids |
    u32 groups | per group: f32 x, f32 y, u32 flags, u32 unk, u8 unk,
    u32 n passives | per passive: u32 node id, u32 orbit, u32 orbit index,
    u32 n conns | per conn: u32 node id, i32 curve radius

Strings/lists are offsets relative to the 0xBB*8 magic (see DATC64_FORMAT.md).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Dict, List, Optional

MAGIC = b"\xbb" * 8
NULL_KEY = 0xFEFEFEFEFEFEFEFE

EXPECTED_ROW_SIZE = 500  # 1.0; 0.5 was 487

OFF_ID = 0
OFF_ICON = 8
OFF_STATS = 16
OFF_STAT1_4 = 32
OFF_NODE_ID = 48
OFF_NAME = 50
OFF_CLASS_START = 58
OFF_KEYSTONE = 74
OFF_NOTABLE = 75
OFF_FLAVOUR = 76
OFF_IS_ONLY_IMAGE = 84
OFF_JEWEL_SOCKET = 101
OFF_ASCENDANCY = 102
OFF_ASCENDANCY_START = 118
OFF_POINTS_GRANTED = 119
OFF_STAT5 = 125
OFF_GRANTED_SKILL = 305
OFF_WEAPON_POINTS = 321
OFF_CONSTRAINT_NODES = 327
OFF_ASCENDANCY_UNLOCK = 343
OFF_STAT6 = 403
OFF_STAT7 = 407
OFF_VARIANT_TYPE = 419
OFF_MULTIPLE_CHOICE = 123
OFF_MULTIPLE_CHOICE_OPTION = 124


class DatTable:
    """Minimal fixed-row .datc64 reader (strings/lists relative to magic)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        self.row_count = struct.unpack_from("<I", self.data, 0)[0]
        self.magic = self.data.find(MAGIC)
        if self.magic < 4 or not self.row_count:
            raise ValueError(f"{path}: not a datc64 table")
        self.row_size, rem = divmod(self.magic - 4, self.row_count)
        if rem:
            raise ValueError(f"{path}: irregular row geometry")

    def row(self, i: int) -> int:
        return 4 + i * self.row_size

    def u8(self, i: int, off: int) -> int:
        return self.data[self.row(i) + off]

    def u16(self, i: int, off: int) -> int:
        return struct.unpack_from("<H", self.data, self.row(i) + off)[0]

    def i32(self, i: int, off: int) -> int:
        return struct.unpack_from("<i", self.data, self.row(i) + off)[0]

    def u64(self, i: int, off: int) -> int:
        return struct.unpack_from("<Q", self.data, self.row(i) + off)[0]

    def string(self, i: int, off: int) -> str:
        ptr = self.u64(i, off)
        start = self.magic + ptr
        if ptr <= 0 or start >= len(self.data):
            return ""
        end = start
        while end + 1 < len(self.data) and self.data[end : end + 2] != b"\x00\x00":
            end += 2
        return self.data[start:end].decode("utf-16-le", errors="replace")

    def key(self, i: int, off: int) -> Optional[int]:
        v = self.u64(i, off)
        return None if v == NULL_KEY else v

    def key_list(self, i: int, off: int) -> List[int]:
        count, ptr = struct.unpack_from("<QQ", self.data, self.row(i) + off)
        if not count or count > 4096:
            return []
        base = self.magic + ptr
        return [struct.unpack_from("<Q", self.data, base + 16 * k)[0] for k in range(count)]

    def self_key_list(self, i: int, off: int) -> List[int]:
        """List of keys into the same table (8 bytes each, not 16)."""
        count, ptr = struct.unpack_from("<QQ", self.data, self.row(i) + off)
        if not count or count > 4096:
            return []
        base = self.magic + ptr
        return [struct.unpack_from("<Q", self.data, base + 8 * k)[0] for k in range(count)]


def read_passive_skills(balance_dir: Path) -> List[Dict[str, Any]]:
    """Decode every passiveskills row with the 1.0 layout.

    Returns dicts with raw keys (stat row indices / ascendancy row) so callers
    resolve them against their own copies of stats/ascendancy tables.
    """
    t = DatTable(Path(balance_dir) / "passiveskills.datc64")
    if t.row_size != EXPECTED_ROW_SIZE:
        raise ValueError(
            f"passiveskills row_size {t.row_size} != {EXPECTED_ROW_SIZE}: layout drifted "
            "again; re-derive offsets (see module docstring)"
        )
    rows = []
    for i in range(t.row_count):
        stat_keys = t.key_list(i, OFF_STATS)
        values = [t.i32(i, OFF_STAT1_4 + 4 * k) for k in range(4)]
        values += [t.i32(i, OFF_STAT5), t.i32(i, OFF_STAT6), t.i32(i, OFF_STAT7)]
        rows.append(
            {
                "row_index": i,
                "id": t.string(i, OFF_ID),
                "icon": t.string(i, OFF_ICON),
                "node_id": t.u16(i, OFF_NODE_ID),
                "name": t.string(i, OFF_NAME),
                "class_start_keys": t.key_list(i, OFF_CLASS_START),
                "is_keystone": bool(t.u8(i, OFF_KEYSTONE)),
                "is_notable": bool(t.u8(i, OFF_NOTABLE)),
                "flavour_text": t.string(i, OFF_FLAVOUR),
                "is_only_image": bool(t.u8(i, OFF_IS_ONLY_IMAGE)),
                "is_jewel_socket": bool(t.u8(i, OFF_JEWEL_SOCKET)),
                "ascendancy_key": t.key(i, OFF_ASCENDANCY),
                "is_ascendancy_start": bool(t.u8(i, OFF_ASCENDANCY_START)),
                "is_multiple_choice": bool(t.u8(i, OFF_MULTIPLE_CHOICE)),
                "is_multiple_choice_option": bool(t.u8(i, OFF_MULTIPLE_CHOICE_OPTION)),
                "passive_points_granted": t.i32(i, OFF_POINTS_GRANTED),
                "granted_skill_key": t.key(i, OFF_GRANTED_SKILL),
                "weapon_points_granted": t.i32(i, OFF_WEAPON_POINTS),
                "stat_keys": stat_keys,
                "stat_values": values[: len(stat_keys)],
                "variant_type_key": t.key(i, OFF_VARIANT_TYPE),
                "constraint_rows": t.self_key_list(i, OFF_CONSTRAINT_NODES),
                "ascendancy_unlock_key": t.key(i, OFF_ASCENDANCY_UNLOCK),
            }
        )
    return rows


def read_passive_variants(balance_dir: Path) -> Dict[int, List[int]]:
    """passiveskillvariants.datc64 -> {variant type row: [option passiveskills rows]}.

    A node whose VariantType (@419) is T offers the player one of the rows
    listed under T (PoB calls these isMultipleChoiceVariant options).
    """
    path = Path(balance_dir) / "passiveskillvariants.datc64"
    if not path.exists():
        return {}
    t = DatTable(path)
    out: Dict[int, List[int]] = {}
    for i in range(t.row_count):
        vtype, option = t.key(i, 0), t.key(i, 16)
        if vtype is not None and option is not None:
            out.setdefault(vtype, []).append(option)
    return out


def read_string_ids(path: Path) -> List[str]:
    """Column-0 Id strings of any table (stats.datc64, characters.datc64...)."""
    t = DatTable(path)
    return [t.string(i, 0) for i in range(t.row_count)]


def read_skill_gem_names(balance_dir: Path) -> Dict[int, str]:
    """skillgems row -> display name (skillgems.BaseItemType@0 -> baseitemtypes.Name@32)."""
    gems = DatTable(Path(balance_dir) / "skillgems.datc64")
    bases = DatTable(Path(balance_dir) / "baseitemtypes.datc64")
    out: Dict[int, str] = {}
    for i in range(gems.row_count):
        base = gems.key(i, 0)
        if base is not None and base < bases.row_count:
            out[i] = bases.string(base, 32)
    return out


def parse_psg(path: Path) -> Dict[str, Any]:
    """Parse a v3 passive skill graph (.psg)."""
    d = Path(path).read_bytes()
    pos = 0

    def take(fmt: str):
        nonlocal pos
        v = struct.unpack_from(fmt, d, pos)[0]
        pos += struct.calcsize(fmt)
        return v

    version = take("<H")
    if version != 3:
        raise ValueError(f"unsupported psg version {version}")
    pos += 11
    roots = [take("<Q") for _ in range(take("<I"))]
    groups = []
    for _ in range(take("<I")):
        g: Dict[str, Any] = {"x": take("<f"), "y": take("<f"), "flags": take("<I")}
        take("<I")
        pos += 1
        passives = []
        for _ in range(take("<I")):
            node = {"id": take("<I"), "orbit": take("<I"), "orbit_index": take("<I")}
            node["connections"] = [
                {"id": take("<I"), "orbit": take("<i")} for _ in range(take("<I"))
            ]
            passives.append(node)
        g["passives"] = passives
        groups.append(g)
    if pos != len(d):
        raise ValueError(f"psg trailing bytes: parsed {pos} of {len(d)}")
    return {"version": version, "roots": roots, "groups": groups}
