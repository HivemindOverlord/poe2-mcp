"""
Per-rarity explicit affix limits (max prefixes / suffixes / total mods).

Source: the game's own ``Data/Balance/rarity.datc64`` (PoE2 1.0, extracted
2026-12-12). The table has 4 rows (Normal, Magic, Rare, Unique), a 40-byte
fixed row, and this layout:

    @0   Id          string ref  ("Normal", "Magic", "Rare", "Unique")
    @8   MinMods     i32         (Magic 1, Rare 4)
    @12  MaxMods     i32         (Magic 2, Rare 6)
    @16  (unnamed)   i32         (Magic 0, Rare 1; likely min prefixes, unverified)
    @20  MaxPrefix   i32         (Magic 1, Rare 3)
    @24  (unnamed)   i32         (Magic 0, Rare 1; likely min suffixes, unverified)
    @28  MaxSuffix   i32         (Magic 1, Rare 3)
    @32  Color       string ref  ("0xff4040ff" etc.)

Normal is all zeros (no explicit mods). Unique is all zeros too, because a
unique's mods are fixed by the unique itself, so uniques are out of scope here.

The values are kept as constants (the table is tiny and stable) and
:func:`read_rarity_table` re-reads the raw table so a test can catch drift
after a patch when the extracted file is present.

Lightweight on purpose: no heavy imports, so handlers and tests can use it.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

# Citation for user-facing output and the PR trail.
AFFIX_LIMITS_SOURCE = "rarity.datc64 (MaxPrefix @20, MaxSuffix @28, MaxMods @12)"

# Rarities that take rolled explicit mods with a prefix/suffix budget.
SUPPORTED_RARITIES = ("normal", "magic", "rare")
DEFAULT_RARITY = "rare"


@dataclass(frozen=True)
class AffixLimits:
    """Explicit-mod budget for one item rarity."""

    rarity: str
    max_prefixes: int
    max_suffixes: int
    max_mods: int


# Values from rarity.datc64 (1.0). Keep in sync via test_affix_limits.py.
RARITY_AFFIX_LIMITS: Dict[str, AffixLimits] = {
    "normal": AffixLimits("normal", max_prefixes=0, max_suffixes=0, max_mods=0),
    "magic": AffixLimits("magic", max_prefixes=1, max_suffixes=1, max_mods=2),
    "rare": AffixLimits("rare", max_prefixes=3, max_suffixes=3, max_mods=6),
}


def normalize_rarity(rarity: str | None) -> str:
    """Lower-case and trim a rarity name; ``None``/empty means the default (rare)."""
    if rarity is None:
        return DEFAULT_RARITY
    text = str(rarity).strip().lower()
    return text or DEFAULT_RARITY


def get_affix_limits(rarity: str | None = None) -> AffixLimits:
    """Return the affix budget for ``rarity`` (default rare).

    Raises:
        ValueError: for unique or unknown rarities (uniques have fixed mods).
    """
    key = normalize_rarity(rarity)
    if key == "unique":
        raise ValueError(
            "Unique items have fixed mods; prefix/suffix limits do not apply. "
            f"Use one of: {', '.join(SUPPORTED_RARITIES)}"
        )
    limits = RARITY_AFFIX_LIMITS.get(key)
    if limits is None:
        raise ValueError(f"Unknown rarity '{rarity}'. Use one of: {', '.join(SUPPORTED_RARITIES)}")
    return limits


def check_affix_counts(prefix_count: int, suffix_count: int, limits: AffixLimits) -> List[str]:
    """Return error strings for any prefix/suffix/total budget the counts exceed."""
    errors: List[str] = []
    name = limits.rarity.capitalize()
    if prefix_count > limits.max_prefixes:
        errors.append(
            f"Too many prefixes for a {name} item: {prefix_count} (max {limits.max_prefixes})"
        )
    if suffix_count > limits.max_suffixes:
        errors.append(
            f"Too many suffixes for a {name} item: {suffix_count} (max {limits.max_suffixes})"
        )
    # Total is implied by the two caps today, but the table carries it separately.
    total = prefix_count + suffix_count
    if total > limits.max_mods and not errors:
        errors.append(f"Too many explicit mods for a {name} item: {total} (max {limits.max_mods})")
    return errors


# ---------------------------------------------------------------------------
# Raw table reader (drift check against the extracted game file)
# ---------------------------------------------------------------------------

_ROW_SIZE = 40
_VAR_MARKER = b"\xbb" * 8


def _read_utf16_string(var_data: bytes, offset: int) -> str:
    end = offset
    while end + 1 < len(var_data) and var_data[end : end + 2] != b"\x00\x00":
        end += 2
    return var_data[offset:end].decode("utf-16-le")


def read_rarity_table(path: Path) -> Dict[str, AffixLimits]:
    """Parse ``rarity.datc64`` into ``{rarity: AffixLimits}`` (lower-case keys).

    Raises:
        ValueError: if the file's row geometry no longer matches the 40-byte layout.
    """
    blob = Path(path).read_bytes()
    row_count = struct.unpack_from("<I", blob, 0)[0]
    marker = blob.find(_VAR_MARKER)
    if marker < 0 or row_count == 0 or (marker - 4) != row_count * _ROW_SIZE:
        raise ValueError(f"rarity.datc64 layout changed: {row_count} rows, var data at {marker}")
    var_data = blob[marker:]
    result: Dict[str, AffixLimits] = {}
    for row in range(row_count):
        base = 4 + row * _ROW_SIZE
        id_offset = struct.unpack_from("<Q", blob, base)[0]
        _min_mods, max_mods, _unk16, max_prefix, _unk24, max_suffix = struct.unpack_from(
            "<6i", blob, base + 8
        )
        name = _read_utf16_string(var_data, id_offset).lower()
        result[name] = AffixLimits(name, max_prefix, max_suffix, max_mods)
    return result
