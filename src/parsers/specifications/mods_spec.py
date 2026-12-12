"""
Mods.datc64 Specification

Binary format specification for the PoE2 mods table.
CORRECTED based on Path of Building spec.lua (authoritative source).

Row Size: 661 bytes (pre-0.5) / 677 (0.5) / 693 (1.0)
Row Count: 14,269 (pre-0.5) / 16,788 (0.5) / 18,697 (1.0)

Field layout verified against PoB's Data/spec.lua on 2025-12-16, re-verified
against the raw 1.0 bytes on 2026-12-12 (see LAYOUT NOTES below).
"""

import struct
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional, Tuple


class GenerationType(IntEnum):
    """Mod generation type enum (offset 106, 4 bytes)."""

    PREFIX = 1  # Craftable prefix mods
    SUFFIX = 2  # Craftable suffix mods
    IMPLICIT = 3  # Implicit mods (synthesis, delve, base)
    CORRUPTED = 5  # Corruption outcome mods


class DomainFlag(IntEnum):
    """Mod domain/type flag (offset 94, 4 bytes)."""

    DEFAULT = 0
    SPECIAL = 1
    UNIQUE = 41


# Mod row constants
#
# IMPORTANT (Patch 0.5 "Return of the Ancients", 2026-05-29):
# The actual row size in 0.5's mods.datc64 is 677 bytes, NOT 661. GGG appended
# 16 bytes of new fields at offsets >= 651. The KNOWN field layout (0..150) is
# preserved — all existing parsers continue to work — so MOD_ROW_SIZE stays at
# 661 as "minimum bytes required to parse the documented fields." Extractors
# should derive the true row size from the .datc64 header instead of hardcoding
# (see scripts/extract_mods_datc64_v2.py for the pattern).
#
# Row counts (informational, derived from header at extraction time):
#   - Nov 2025 / pre-0.5: 14,269 rows, 661 bytes/row → 9,432,201 bytes table
#   - May 2026 / 0.5+:    16,788 rows, 677 bytes/row → 11,365,476 bytes table
#   (mods.datc64 file size: 11.97 MB pre-0.5 → 13.63 MB in 0.5)
MOD_ROW_SIZE = 661  # Minimum bytes required to parse documented fields
MOD_ROW_COUNT = 14269  # Historical baseline; ACTUAL count comes from .datc64 header

# 0.5 reference values (informational only — DO NOT hardcode these in parsers;
# extractors should always derive count + row size from the file header).
MOD_ROW_SIZE_0_5 = 677
MOD_ROW_COUNT_0_5 = 16788

# 1.0 reference values (PoE2 1.0 full release, patched 2026-12-11).
#
# LAYOUT NOTES (1.0, verified empirically on the raw bytes 2026-12-12):
# 1.0 INSERTED one 16-byte List<Int> column at offset 238 (directly after the
# AuraFlags list at 222). Every column from 238 onward shifts +16 bytes; the
# row grows 677 -> 693. Offsets 0..237 — everything parse_mod_row reads
# (0..157) plus SpawnTags at 158 — are UNCHANGED.
# Evidence (16,472 mod Ids common to 0.5 and 1.0):
#   - Stat5Value old@278 == new@294 for 16,469/16,472 common mods
#   - Stat6Value old@382 == new@398 for 16,470
#   - MaxLevel+Bool old@406 == new@422 for 16,470; HASH32 old@612 == new@628
#     for 16,472; NodeType..SpawnLevel_Override old@652 == new@668 for 16,472
#   - new@238 parses as a valid list header for 100% of rows (only 7 non-empty:
#     ExpeditionLogbook* mods, value [54]); the old@238 contents (Daemon string
#     pointer onward) now live at 254.
#   - SpawnWeight (last column, old@661 / new@677) has exactly as many entries as
#     SpawnTags@158 for every row (0 mismatches) — confirms the tail alignment.
# PoB's 1.0 spec.lua Mods table (oracle only) sums to 693 with the same insert.
MOD_ROW_SIZE_1_0 = 693
MOD_ROW_COUNT_1_0 = 18697
LAYOUT_1_0_INSERT_OFFSET = 238  # new 16-byte List<Int> (unnamed) in 1.0
LAYOUT_1_0_INSERT_SIZE = 16

# Offsets of the columns past the 1.0 insertion point, per layout. Keys are the
# documented field names; values are byte offsets within the row. Only columns
# this codebase consumes are listed.
_LATE_FIELDS_0_5 = {
    "stat5_value": 278,  # Interval
    "stat5_key": 286,  # Key -> Stats
    "generation_weight_tags": 334,  # List<Key -> Tags>
    "generation_weight_values": 350,  # List<Int>
    "stat6_value": 382,  # Interval
    "stat6_key": 390,  # Key -> Stats
    "max_level": 406,  # Int
    "spawn_weights": 661,  # List<Int>, parallel to SpawnTags (0.5+ only)
}


def mod_layout_offsets(row_size: int) -> Dict[str, int]:
    """Return offsets of the late (post-offset-238) Mods columns for a row size.

    - row_size >= 693 (1.0+): 0.5 offsets shifted +16 (1.0 insert at 238).
    - 677 <= row_size < 693 (0.5): the 0.5 offsets.
    - smaller (pre-0.5, 661): empty dict — that layout was never verified for
      these columns, so callers must not read them.

    A future patch that grows the row past 693 is assumed to append at the end
    (as 0.5 did) — the extractor's parallel-list self-check (SpawnWeight count
    must equal SpawnTags count) catches it if that assumption breaks.
    """
    if row_size >= MOD_ROW_SIZE_1_0:
        return {k: v + LAYOUT_1_0_INSERT_SIZE for k, v in _LATE_FIELDS_0_5.items()}
    if row_size >= MOD_ROW_SIZE_0_5:
        return dict(_LATE_FIELDS_0_5)
    return {}


# =============================================================================
# FIELD LAYOUT (from PoB spec.lua)
# =============================================================================
# Field 0:  Id (String, 8 bytes)           -> offset 0
# Field 1:  Hash (UInt16, 2 bytes)         -> offset 8
# Field 2:  Type (Key, 16 bytes)           -> offset 10
# Field 3:  Level (Int, 4 bytes)           -> offset 26
# Field 4:  Stat1 (Key, 16 bytes)          -> offset 30   <- STAT KEY
# Field 5:  Stat2 (Key, 16 bytes)          -> offset 46   <- STAT KEY
# Field 6:  Stat3 (Key, 16 bytes)          -> offset 62   <- STAT KEY
# Field 7:  Stat4 (Key, 16 bytes)          -> offset 78   <- STAT KEY
# Field 8:  Domain (Enum, 4 bytes)         -> offset 94
# Field 9:  Name (String, 8 bytes)         -> offset 98
# Field 10: GenerationType (Enum, 4 bytes) -> offset 106
# Field 11: Family (List, 16 bytes)        -> offset 110
# Field 12: Stat1Value (Interval, 8 bytes) -> offset 126  <- STAT VALUE (min+max)
# Field 13: Stat2Value (Interval, 8 bytes) -> offset 134  <- STAT VALUE
# Field 14: Stat3Value (Interval, 8 bytes) -> offset 142  <- STAT VALUE
# Field 15: Stat4Value (Interval, 8 bytes) -> offset 150  <- STAT VALUE
# Field 16: SpawnTags (List<Key>)         -> offset 158
# ... (more lists; 1.0 inserts a List<Int> at 238, shifting all later fields)
# Stat5Value / Stat5 / Stat6Value / Stat6 / MaxLevel / SpawnWeight -> see
# mod_layout_offsets(row_size) (0.5: Stat5Value@278; 1.0: Stat5Value@294)
# =============================================================================

# Key field offsets (16-byte Key references to Stats table)
# A Key in .datc64 format is 16 bytes: 8-byte row index + 8-byte table reference
# Empty keys are marked with 0xFEFEFEFEFEFEFEFE patterns
STAT_KEY_OFFSETS = [30, 46, 62, 78]  # Stat1-4

# Value field offsets (8-byte Interval: INT32 min + INT32 max)
STAT_VALUE_OFFSETS = [126, 134, 142, 150]  # Stat1Value-4Value

# Core field offsets
FIELD_OFFSETS = {
    "id_ptr": 0,  # String pointer (8 bytes)
    "hash": 8,  # UInt16 (2 bytes)
    "type_key": 10,  # Key reference (16 bytes)
    "level": 26,  # Int (4 bytes) - level requirement
    "stat1_key": 30,  # Key to Stats table (16 bytes)
    "stat2_key": 46,  # Key to Stats table (16 bytes)
    "stat3_key": 62,  # Key to Stats table (16 bytes)
    "stat4_key": 78,  # Key to Stats table (16 bytes)
    "domain": 94,  # Enum (4 bytes)
    "name_ptr": 98,  # String pointer (8 bytes)
    "generation_type": 106,  # Enum (4 bytes)
    "family_list": 110,  # List (16 bytes: 8-byte count + 8-byte offset)
    "stat1_value": 126,  # Interval (8 bytes: min INT32 + max INT32)
    "stat2_value": 134,  # Interval (8 bytes)
    "stat3_value": 142,  # Interval (8 bytes)
    "stat4_value": 150,  # Interval (8 bytes)
}

# Null key marker (used when stat slot is empty)
NULL_KEY_MARKER = 0xFEFEFEFEFEFEFEFE


@dataclass
class StatEntry:
    """A single stat modification with key reference and value range."""

    stat_key: int  # Row index in stats.datc64 (0 = empty, else 1-based index)
    stat_key_high: int  # High 8 bytes of Key (usually table reference or padding)
    min_value: int  # Minimum roll value (INT32)
    max_value: int  # Maximum roll value (INT32)

    @property
    def is_empty(self) -> bool:
        """Check if this stat slot is empty (no stat assigned)."""
        return self.stat_key == 0 or self.stat_key == NULL_KEY_MARKER

    @property
    def stat_index(self) -> int:
        """Get the stat row index (for cross-referencing with stats.datc64)."""
        if self.is_empty:
            return 0
        return self.stat_key


@dataclass
class ModRecord:
    """Parsed mod record from mods.datc64."""

    row_index: int

    # Core fields
    mod_id_ptr: int  # Offset 0: String pointer to mod ID
    hash_value: int  # Offset 8: UInt16 hash
    type_key: int  # Offset 10: Key to ModType table
    level_requirement: int  # Offset 26: Minimum item level required
    domain: int  # Offset 94: Domain enum
    name_ptr: int  # Offset 98: String pointer to display name
    generation_type: int  # Offset 106: PREFIX/SUFFIX/IMPLICIT/CORRUPTED

    # Stat entries (up to 4 stats, Stat5/6 require additional parsing)
    stats: List[StatEntry] = field(default_factory=list)

    # Resolved strings (filled in after parsing)
    mod_id: str = ""
    display_name: str = ""

    @property
    def is_prefix(self) -> bool:
        return self.generation_type == GenerationType.PREFIX

    @property
    def is_suffix(self) -> bool:
        return self.generation_type == GenerationType.SUFFIX

    @property
    def is_implicit(self) -> bool:
        return self.generation_type == GenerationType.IMPLICIT

    @property
    def is_corrupted(self) -> bool:
        return self.generation_type == GenerationType.CORRUPTED

    @property
    def generation_type_name(self) -> str:
        """Human-readable generation type."""
        try:
            return GenerationType(self.generation_type).name
        except ValueError:
            return f"UNKNOWN({self.generation_type})"

    @property
    def active_stats(self) -> List[StatEntry]:
        """Returns only non-empty stat entries."""
        return [stat for stat in self.stats if not stat.is_empty]

    @property
    def stat_count(self) -> int:
        """Number of active stats on this mod."""
        return len(self.active_stats)


def read_key(data: bytes, offset: int) -> Tuple[int, int]:
    """
    Read a 16-byte Key field.

    Returns:
        Tuple of (row_index, high_bytes)
        - row_index: First 8 bytes as unsigned long (row reference)
        - high_bytes: Second 8 bytes (usually table ref or padding)
    """
    low = struct.unpack("<Q", data[offset : offset + 8])[0]
    high = struct.unpack("<Q", data[offset + 8 : offset + 16])[0]
    return (low, high)


def read_interval(data: bytes, offset: int) -> Tuple[int, int]:
    """
    Read an 8-byte Interval field (min/max pair).

    Returns:
        Tuple of (min_value, max_value) as signed INT32
    """
    min_val = struct.unpack("<i", data[offset : offset + 4])[0]
    max_val = struct.unpack("<i", data[offset + 4 : offset + 8])[0]
    return (min_val, max_val)


def read_list_header(data: bytes, offset: int) -> Tuple[int, int]:
    """
    Read a 16-byte List field header: 8-byte element count + 8-byte data offset.

    The data offset is relative to the file's data-section start (the magic
    separator). Returns (count, data_offset).
    """
    count = struct.unpack("<Q", data[offset : offset + 8])[0]
    data_off = struct.unpack("<Q", data[offset + 8 : offset + 16])[0]
    return (count, data_off)


# SpawnTags is a List<Key->Tags> at offset 158 (immediately after Stat4Value,
# offset 150 + 8). Confirmed against PoB's spec.lua Mods table (field order:
# ... Stat4Value, SpawnTags, <int>, Tags, ...) and verified empirically on the
# 0.5 and 1.0 mods.datc64. The List<Int> right after SpawnTags (174) is empty
# in every row; the real parallel values list is SpawnWeight, the LAST column
# (0.5: 661, 1.0: 677) — see parse_spawn_weights(). Its values are 0/1
# eligibility flags (e.g. Strength1 ends with ('default', 0)).
SPAWN_TAGS_LIST_OFFSET = 158
# Defensive cap: a real spawn-tag list is small (<~40). A wild count means we
# parsed a monster/garbage row — return nothing rather than read out of bounds.
MAX_SPAWN_TAGS = 64


def parse_spawn_tag_indices(
    row_data: bytes,
    full_data: bytes,
    data_section_start: int,
) -> List[int]:
    """
    Resolve a mod row's SpawnTags list into tag row indices (into the Tags table).

    Args:
        row_data: the mod's own row bytes (>= MOD_ROW_SIZE).
        full_data: the entire mods.datc64 file bytes (the list points into the
            shared data section).
        data_section_start: offset of the data section (the magic separator).

    Returns:
        List of tag row indices (resolve to names via the Tags table). Empty on
        any out-of-range / implausible header.
    """
    if len(row_data) < SPAWN_TAGS_LIST_OFFSET + 16:
        return []
    count, data_off = read_list_header(row_data, SPAWN_TAGS_LIST_OFFSET)
    if count == 0 or count > MAX_SPAWN_TAGS:
        return []
    base = data_section_start + data_off
    if base < 0 or base + count * 16 > len(full_data):
        return []
    indices = []
    for i in range(count):
        koff = base + i * 16
        indices.append(struct.unpack("<Q", full_data[koff : koff + 8])[0])
    return indices


def parse_spawn_weights(
    row_data: bytes,
    full_data: bytes,
    data_section_start: int,
) -> Optional[List[int]]:
    """
    Resolve a mod row's SpawnWeight list (List<Int>, parallel to SpawnTags).

    `row_data` must be the FULL row (its length selects the layout). Returns
    None when the layout has no SpawnWeight column (pre-0.5) or the header is
    implausible; [] for an empty list.

    NOTE: client-side values are 0/1 eligibility flags (1 = can roll on that
    tag, 0 = explicitly excluded, e.g. the trailing 'default' entry), not the
    server-side relative spawn weights.
    """
    off = mod_layout_offsets(len(row_data)).get("spawn_weights")
    if off is None or len(row_data) < off + 16:
        return None
    count, data_off = read_list_header(row_data, off)
    if count == 0:
        return []
    if count > MAX_SPAWN_TAGS:
        return None
    base = data_section_start + data_off
    if base < 0 or base + count * 4 > len(full_data):
        return None
    return list(struct.unpack_from(f"<{count}i", full_data, base))


def parse_extended_stats(row_data: bytes) -> List[StatEntry]:
    """
    Parse the Stat5/Stat6 slots, which live past the 1.0 insertion point.

    `row_data` must be the FULL row (its length selects the layout). Returns
    [Stat5, Stat6] for 0.5/1.0 layouts, [] for layouts where these columns
    were never verified (pre-0.5).
    """
    offs = mod_layout_offsets(len(row_data))
    if not offs:
        return []
    out = []
    for n in (5, 6):
        key, key_high = read_key(row_data, offs[f"stat{n}_key"])
        mn, mx = read_interval(row_data, offs[f"stat{n}_value"])
        out.append(StatEntry(stat_key=key, stat_key_high=key_high, min_value=mn, max_value=mx))
    return out


def parse_mod_row(data: bytes, row_index: int = 0) -> ModRecord:
    """
    Parse the layout-stable head of a mod row (Stat1-4, core fields).

    Args:
        data: >= MOD_ROW_SIZE bytes of raw mod data (661/677/693 all accepted)
        row_index: Row index in the table

    Returns:
        ModRecord with parsed fields
    """
    # Accept >= MOD_ROW_SIZE rather than strict equality. 0.5 grew the row to
    # 677 bytes and 1.0 to 693 (insert at offset 238); the fields read here
    # (0..157) are unchanged across all three layouts, so anything at least
    # MOD_ROW_SIZE bytes long parses with the same offsets. Columns past 238
    # are layout-dependent — use mod_layout_offsets()/parse_extended_stats().
    if len(data) < MOD_ROW_SIZE:
        raise ValueError(f"Expected >= {MOD_ROW_SIZE} bytes, got {len(data)}")

    # Parse core fields
    mod_id_ptr = struct.unpack("<Q", data[0:8])[0]
    hash_value = struct.unpack("<H", data[8:10])[0]
    type_key, _ = read_key(data, 10)
    level_requirement = struct.unpack("<i", data[26:30])[0]
    domain = struct.unpack("<i", data[94:98])[0]
    name_ptr = struct.unpack("<Q", data[98:106])[0]
    generation_type = struct.unpack("<i", data[106:110])[0]

    # Parse stat entries (4 slots)
    stats = []
    for i in range(4):
        key_offset = STAT_KEY_OFFSETS[i]
        value_offset = STAT_VALUE_OFFSETS[i]

        stat_key, stat_key_high = read_key(data, key_offset)
        min_val, max_val = read_interval(data, value_offset)

        stats.append(
            StatEntry(
                stat_key=stat_key, stat_key_high=stat_key_high, min_value=min_val, max_value=max_val
            )
        )

    return ModRecord(
        row_index=row_index,
        mod_id_ptr=mod_id_ptr,
        hash_value=hash_value,
        type_key=type_key,
        level_requirement=level_requirement,
        domain=domain,
        name_ptr=name_ptr,
        generation_type=generation_type,
        stats=stats,
    )


def extract_mod_family(mod_id: str) -> Tuple[str, int]:
    """
    Extract mod family name and tier from mod ID.

    Example: "Strength5" -> ("Strength", 5)
             "LocalIncreasedPhysicalDamagePercent" -> ("LocalIncreasedPhysicalDamagePercent", 0)

    Returns:
        Tuple of (family_name, tier_number)
    """
    import re

    match = re.match(r"^(.+?)(\d+)$", mod_id)
    if match:
        return (match.group(1), int(match.group(2)))
    return (mod_id, 0)


# =============================================================================
# VALIDATION UTILITIES
# =============================================================================


def validate_stat_key(stat_key: int, max_index: int = 24155) -> bool:
    """
    Validate that a stat key is within valid range.

    `max_index` defaults to the historic pre-0.5 bound (24,155). Pass the live
    stats.datc64 row count when validating current data (0.5: 26,943 rows;
    1.0: 30,149 rows).
    """
    if stat_key == 0 or stat_key == NULL_KEY_MARKER:
        return True  # Empty slot is valid
    return 0 < stat_key <= max_index


def validate_generation_type(gen_type: int) -> bool:
    """Validate generation type enum value."""
    return gen_type in [1, 2, 3, 5]


def validate_mod_record(record: ModRecord) -> List[str]:
    """
    Validate a parsed mod record.

    Returns:
        List of validation error messages (empty if valid)
    """
    errors = []

    # Check generation type
    if not validate_generation_type(record.generation_type):
        errors.append(f"Invalid generation_type: {record.generation_type}")

    # Check level requirement (should be 1-100)
    if not (0 <= record.level_requirement <= 100):
        errors.append(f"Invalid level_requirement: {record.level_requirement}")

    # Check stat keys
    for i, stat in enumerate(record.stats):
        if not validate_stat_key(stat.stat_key):
            errors.append(f"Invalid stat{i+1}_key: {stat.stat_key}")

    return errors
