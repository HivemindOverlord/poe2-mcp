"""
GrantedEffects / GrantedEffectsPerLevel .datc64 spec (campaign C1, fires 7-12;
re-mapped for PoE2 1.0, 2026-12-12).

Reverse-engineered layout. Verified against BOTH extractions:
  0.5: grantedeffects 8,339 x 297B; grantedeffectsperlevel 34,169 x 116B
  1.0: grantedeffects 9,963 x 298B; grantedeffectsperlevel 50,012 x 120B

grantedeffects.datc64 row (1.0, 298 bytes; column order cross-checked
against the PoB2 1.0 Export/spec.lua, whose total width matches):
    @0   u64  Id string ref (offset into the variable section, relative to
               the 0xBB-magic position; UTF-16LE)
    @8   bool IsSupport
    @76  i32  CastTime (ms)
    @209 list CostType -> costtypes.datc64 rows (u64 count, u64 offset to
               an array of 16-byte keys). Entry i names the resource of
               GEPL CostAmounts[i].

grantedeffectsperlevel.datc64 row (1.0, 120 bytes; 0.5 was 116 - GGG
APPENDED one i32 at @116, every pre-existing column kept its offset):
    @0   u32  GrantedEffects row index (foreign key)
    @16  u32  gem level (1..40)
    @20  i32  CostMultiplier (100 = no change; supports use it as the
               "Cost Multiplier" shown in-game)
    @84  i32  SpiritReservation (flat spirit; 0 = none)  <- NEW in this
               spec: the old note "spirit is not in this table" was wrong,
               the spirit gems' cost LIST is empty (count 0), their spirit
               lives in its own column.
    @92  u64  CostAmounts count
    @100 u64  CostAmounts offset into the variable section (relative to
               the 0xBB-magic position). The pool is DEDUPLICATED across
               effects: levels sharing a cost value share a pointer
               (Essence Drain L5 and Fireball L1 both -> ptr 12 -> 10 mana).
               MUST be gated on the count: count==0 rows still carry a
               stale/shared pointer (spirit gems point at ptr 12 = "10").
    @108 f32  per-level effectiveness multiplier (1.0 at L1)
    @112 i32  ReservationMultiplier (100 = no change)
    @116 i32  (1.0 only) unknown, 0 for every row sampled

costtypes.datc64 row (37 bytes): @0 String Resource ("Mana", "Life", ...).

The PoB2 clone serves as reconciliation ORACLE for this spec - see
tests/test_granted_effects_spec.py for the full-corpus delta check.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MAGIC = b"\xbb" * 8

# grantedeffects columns
GE_IS_SUPPORT_OFFSET = 8
GE_CAST_TIME_OFFSET = 76
GE_COST_TYPES_OFFSET = 209

# grantedeffectsperlevel columns
GEPL_FK_OFFSET = 0
GEPL_LEVEL_OFFSET = 16
GEPL_COST_MULTIPLIER_OFFSET = 20
GEPL_SPIRIT_RESERVATION_OFFSET = 84
GEPL_COST_COUNT_OFFSET = 92
GEPL_COST_PTR_OFFSET = 100
GEPL_EFFECTIVENESS_OFFSET = 108
GEPL_RESERVATION_MULTIPLIER_OFFSET = 112

# Smallest row widths these offsets are valid for (0.5 layout). Anything
# narrower means GGG moved columns and the spec must be re-mapped.
GE_MIN_ROW_SIZE = 297
GEPL_MIN_ROW_SIZE = 116


def read_utf16_string(data: bytes, magic_pos: int, ref: int) -> Optional[str]:
    """Read a UTF-16LE NUL-terminated string at magic_pos + ref."""
    start = magic_pos + ref
    if not (magic_pos <= start < len(data)):
        return None
    end = start
    while end + 1 < len(data) and data[end : end + 2] != b"\x00\x00":
        end += 2
    try:
        return data[start:end].decode("utf-16-le", errors="strict")
    except UnicodeDecodeError:
        return None


class GrantedEffectsTables:
    """Parsed view over grantedeffects + grantedeffectsperlevel (+ costtypes)."""

    def __init__(self, balance_dir: Path):
        self.balance_dir = Path(balance_dir)
        self._ge: Optional[bytes] = None
        self._gepl: Optional[bytes] = None
        self._effect_rows: Optional[Dict[str, int]] = None
        self._per_level: Optional[Dict[int, Dict[int, dict]]] = None
        self._cost_type_names: Optional[List[str]] = None
        self._loaded = False

    # -- table plumbing ----------------------------------------------------

    @staticmethod
    def _geometry(data: bytes):
        row_count = struct.unpack_from("<I", data, 0)[0]
        magic_pos = data.find(MAGIC)
        if magic_pos < 4 or row_count == 0:
            raise ValueError("not a datc64 table (no magic / zero rows)")
        row_size, rem = divmod(magic_pos - 4, row_count)
        if rem:
            raise ValueError(
                f"irregular geometry: {magic_pos - 4} fixed bytes / "
                f"{row_count} rows leaves remainder {rem}"
            )
        return row_count, row_size, magic_pos

    def _ensure_loaded(self):
        if self._loaded:
            return
        self._ge = (self.balance_dir / "grantedeffects.datc64").read_bytes()
        self._gepl = (self.balance_dir / "grantedeffectsperlevel.datc64").read_bytes()
        self._loaded = True

    # -- costtypes ---------------------------------------------------------

    def cost_type_names(self) -> List[str]:
        """costtypes row index -> Resource string ("Mana", "Life", ...)."""
        if self._cost_type_names is not None:
            return self._cost_type_names
        path = self.balance_dir / "costtypes.datc64"
        names: List[str] = []
        if path.exists():
            data = path.read_bytes()
            row_count, row_size, magic_pos = self._geometry(data)
            for i in range(row_count):
                ref = struct.unpack_from("<Q", data, 4 + i * row_size)[0]
                names.append(read_utf16_string(data, magic_pos, ref) or "")
        self._cost_type_names = names
        return names

    # -- grantedeffects: id -> row index ------------------------------------

    def effect_rows(self) -> Dict[str, int]:
        """Map every effect id string to its grantedeffects row index.

        Row column 0 is a u64 ref to the id string (UTF-16LE), relative
        to the magic position. Built once by walking all rows and
        reading each id - O(rows), no scanning.
        """
        self._ensure_loaded()
        if self._effect_rows is not None:
            return self._effect_rows
        ge = self._ge
        row_count, row_size, magic_pos = self._geometry(ge)
        out: Dict[str, int] = {}
        for i in range(row_count):
            ref = struct.unpack_from("<Q", ge, 4 + i * row_size)[0]
            effect_id = read_utf16_string(ge, magic_pos, ref)
            if effect_id:
                out[effect_id] = i
        self._effect_rows = out
        return out

    def effect_cost_types(self, effect_row: int) -> List[str]:
        """Resource names of an effect's CostType list (GE @209)."""
        self._ensure_loaded()
        ge = self._ge
        row_count, row_size, magic_pos = self._geometry(ge)
        if row_size < GE_MIN_ROW_SIZE or not (0 <= effect_row < row_count):
            return []
        base = 4 + effect_row * row_size + GE_COST_TYPES_OFFSET
        count, off = struct.unpack_from("<QQ", ge, base)
        if count == 0 or count > 8:
            return []
        names = self.cost_type_names()
        out = []
        for k in range(count):
            key = struct.unpack_from("<Q", ge, magic_pos + off + 16 * k)[0]
            out.append(names[key] if key < len(names) else f"costtype_{key}")
        return out

    def effect_is_support(self, effect_row: int) -> bool:
        self._ensure_loaded()
        row_count, row_size, _ = self._geometry(self._ge)
        return self._ge[4 + effect_row * row_size + GE_IS_SUPPORT_OFFSET] == 1

    # -- grantedeffectsperlevel ---------------------------------------------

    def per_level_rows(self) -> Dict[int, Dict[int, dict]]:
        """{effect_row: {level: {...}}} for every GEPL row.

        Each level dict carries:
          cost_amounts          list[int] (count-gated; [] = no cost)
          spirit_reservation    int (0 = none)
          cost_multiplier       int (100 = unchanged)
          reservation_multiplier int (100 = unchanged)
          effectiveness         float
        """
        if self._per_level is not None:
            return self._per_level
        self._ensure_loaded()
        g = self._gepl
        row_count, row_size, magic_pos = self._geometry(g)
        if row_size < GEPL_MIN_ROW_SIZE:
            raise ValueError(
                f"grantedeffectsperlevel row size {row_size} < {GEPL_MIN_ROW_SIZE}: "
                f"layout changed, re-map the spec"
            )
        var_size = len(g) - magic_pos
        out: Dict[int, Dict[int, dict]] = {}
        for i in range(row_count):
            base = 4 + i * row_size
            fk = struct.unpack_from("<I", g, base + GEPL_FK_OFFSET)[0]
            level = struct.unpack_from("<I", g, base + GEPL_LEVEL_OFFSET)[0]
            if not (1 <= level <= 60):
                continue
            count = struct.unpack_from("<Q", g, base + GEPL_COST_COUNT_OFFSET)[0]
            ptr = struct.unpack_from("<Q", g, base + GEPL_COST_PTR_OFFSET)[0]
            amounts: List[int] = []
            if 0 < count <= 8 and 0 < ptr and ptr + 4 * count <= var_size:
                amounts = list(struct.unpack_from(f"<{count}I", g, magic_pos + ptr))
            out.setdefault(fk, {})[level] = {
                "cost_amounts": amounts,
                "spirit_reservation": struct.unpack_from(
                    "<i", g, base + GEPL_SPIRIT_RESERVATION_OFFSET
                )[0],
                "cost_multiplier": struct.unpack_from("<i", g, base + GEPL_COST_MULTIPLIER_OFFSET)[
                    0
                ],
                "reservation_multiplier": struct.unpack_from(
                    "<i", g, base + GEPL_RESERVATION_MULTIPLIER_OFFSET
                )[0],
                "effectiveness": struct.unpack_from("<f", g, base + GEPL_EFFECTIVENESS_OFFSET)[0],
            }
        self._per_level = out
        return out

    def per_level_costs(self) -> Dict[int, Dict[int, int]]:
        """{effect_row_index: {level: primary_cost_amount}} (legacy view).

        Primary = CostAmounts[0]. Levels with an empty cost list (spirit
        gems, passive-only effects) are omitted - the pre-1.0 spec read the
        pointer without its count and reported phantom costs for those.
        """
        out: Dict[int, Dict[int, int]] = {}
        for fk, levels in self.per_level_rows().items():
            for level, row in levels.items():
                if row["cost_amounts"]:
                    out.setdefault(fk, {})[level] = row["cost_amounts"][0]
        return out

    def costs_by_effect_id(self) -> Dict[str, Dict[int, int]]:
        """{effect_id_string: {level: primary_cost_amount}} - the joined view."""
        rows = self.effect_rows()
        costs = self.per_level_costs()
        return {effect_id: costs[row] for effect_id, row in rows.items() if row in costs}

    def typed_costs_by_effect_id(self) -> Dict[str, Dict[int, Dict[str, int]]]:
        """{effect_id: {level: {resource: amount}}} using GE CostType names.

        Mirrors PoB's `level.cost[CostType[i].Resource] = CostAmounts[i]`.
        """
        rows = self.effect_rows()
        per_level = self.per_level_rows()
        out: Dict[str, Dict[int, Dict[str, int]]] = {}
        for effect_id, row in rows.items():
            levels = per_level.get(row)
            if not levels:
                continue
            types = self.effect_cost_types(row)
            typed: Dict[int, Dict[str, int]] = {}
            for level, lv in levels.items():
                amounts = lv["cost_amounts"]
                if not amounts:
                    continue
                typed[level] = {
                    (types[k] if k < len(types) else f"cost_{k}"): amt
                    for k, amt in enumerate(amounts)
                }
            if typed:
                out[effect_id] = typed
        return out

    def spirit_by_effect_id(self) -> Dict[str, Dict[int, int]]:
        """{effect_id: {level: flat_spirit_reservation}} (non-zero only)."""
        rows = self.effect_rows()
        per_level = self.per_level_rows()
        out: Dict[str, Dict[int, int]] = {}
        for effect_id, row in rows.items():
            spirit = {
                lv: r["spirit_reservation"]
                for lv, r in (per_level.get(row) or {}).items()
                if r["spirit_reservation"]
            }
            if spirit:
                out[effect_id] = spirit
        return out

    def level_row(self, effect_id: str, level: int) -> Optional[dict]:
        row = self.effect_rows().get(effect_id)
        if row is None:
            return None
        return (self.per_level_rows().get(row) or {}).get(level)


def load_granted_effects(extracted_root: Path | str) -> GrantedEffectsTables:
    """Convenience constructor from the extraction root
    (e.g. data/extracted -> data/extracted/data/balance)."""
    root = Path(extracted_root)
    balance = root / "data" / "balance"
    if not balance.exists():
        balance = root / "Data" / "balance"
    return GrantedEffectsTables(balance)


def cost_summary(levels: Dict[int, Dict[str, int]]) -> Tuple[int, int]:
    """(min_level, max_level) helper for reporting."""
    keys = sorted(levels)
    return (keys[0], keys[-1]) if keys else (0, 0)
