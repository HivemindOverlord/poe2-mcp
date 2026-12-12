"""
CSD stat-text renderer — turns (stat_id, value) pairs into the game's own
English display lines using the raw ``.csd`` stat-description files extracted
from the local PoE2 install (``data/extracted/Data/statdescriptions/``).

Why this exists (1.0 passive-tree refresh, 2026-12):
  ``passiveskills.datc64`` carries each node's stats as Stats-table keys plus
  integer values (Stat1..Stat7). Turning those into "15% increased chance to
  Shock" needs the stat-description grammar. Pre-1.0 the node TEXT was copied
  from Path of Building; this module renders it from game files instead, so
  passive node stats are canonical end-to-end.

  It parses the raw ``.csd`` directly (not ``data/game/stat_descriptions/``)
  because that JSON dataset's v1 parser accepts a single range token per
  variant and therefore drops every multi-stat description block (~300 of
  them, incl. most ascendancy notables).

Data flow:
  CsdRenderer(dir).render({stat_id: value}, scope)  ->  ["line", ...]
    1. load scope file + its ``include`` parents (child scope wins)
    2. pick the description blocks that mention any non-zero stat
    3. order: parent scope first, then file order (game tooltip order)
    4. per block: first English variant whose ranges match -> apply value
       handlers (negate, divide_by_*, ms->s, ...) -> substitute placeholders
    5. strip [Keyword|Display] hyperlink markup, split on \\n

The handler semantics mirror the documented csd grammar (also implemented by
PoB's StatDescriber, which served as the reconciliation oracle — see
scripts/extract_passive_tree_v2.py for the measured match rate).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_INCLUDE_RE = re.compile(r'include "Data/StatDescriptions/(.+?)\.csd"', re.I)
_VARIANT_RE = re.compile(r'^\s*([!\d\-#| ]+?)\s*([A-Za-z_]\w*)?\s*"(.*?)"\s*(.*)$')
_STATS_LINE_RE = re.compile(r"^\s*(\d+)\s+(.+)$")


@dataclass
class _Variant:
    limits: List[Tuple[object, object]]
    text: str
    handlers: List[Tuple[str, int]]


@dataclass
class _Block:
    stats: List[str]
    variants: List[_Variant] = field(default_factory=list)
    order: int = 0


@dataclass
class _Scope:
    name: str
    parent: Optional[str]
    blocks: List[_Block]
    index: Dict[str, int]  # stat_id -> block index


def _round(value: float, places: int = 0) -> float:
    """Half-away-from-zero rounding (Lua-style), not banker's rounding."""
    factor = 10**places
    return math.floor(abs(value) * factor + 0.5) / factor * (1 if value >= 0 else -1)


def _parse_limit(token: str) -> Tuple[object, object]:
    if token == "#":
        return ("#", "#")
    if re.fullmatch(r"-?\d+", token):
        return (int(token), int(token))
    neg = re.fullmatch(r"!(-?\d+)", token)
    if neg:
        return ("!", int(neg.group(1)))
    lo, _, hi = token.partition("|")

    def bound(part: str) -> object:
        return int(part) if re.fullmatch(r"-?\d+", part) else "#"

    return (bound(lo), bound(hi))


def clean_markup(text: str) -> str:
    """Strip game hyperlink markup: [Key|Display] -> Display, [Key] -> Key."""
    text = re.sub(r"<[^>]+>\{([^}]+)\}", r"\1", text)
    text = re.sub(r"\[([^|\]]+)\]", r"\1", text)
    text = re.sub(r"\[[^|\]]+\|([^\]]+)\]", r"\1", text)
    return text


def _parse_csd(text: str, name: str) -> _Scope:
    blocks: List[_Block] = []
    index: Dict[str, int] = {}
    parent: Optional[str] = None
    cur: Optional[_Block] = None
    in_english = False
    expect_stats = False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        inc = _INCLUDE_RE.match(line)
        if inc:
            parent = inc.group(1).replace("\\", "/").lower()
            continue
        if line.startswith("no_description"):
            cur = None
            continue
        if line == "description" or line.startswith("description ") or line == "handed_description":
            cur = _Block(stats=[], order=len(blocks))
            blocks.append(cur)
            in_english = True
            expect_stats = True
            continue
        if cur is None:
            continue
        if expect_stats:
            m = _STATS_LINE_RE.match(line)
            if m:
                cur.stats = m.group(2).split()
                # Last definition wins when a stat is described twice in one
                # file (the game ships a few superseded duplicates).
                for st in cur.stats:
                    index[st] = len(blocks) - 1
                expect_stats = False
            continue
        if line.startswith("lang "):
            in_english = False
            continue
        if not in_english or line.startswith("table_only"):
            continue
        vm = _VARIANT_RE.match(line)
        if not vm:
            continue  # variant-count lines ("1", "4") and anything unrecognised
        limits_str, quality, body, special = vm.groups()
        if quality and "gem_quality" in quality:
            continue  # quality-only phrasing, never shown on passives/mods
        limits = [_parse_limit(tok) for tok in limits_str.split()]
        if len(limits) != len(cur.stats):
            continue
        tokens = special.split()
        handlers: List[Tuple[str, int]] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok == "canonical_line":
                i += 1
                continue
            if i + 1 < len(tokens) and re.fullmatch(r"\d+", tokens[i + 1]):
                handlers.append((tok, int(tokens[i + 1])))
                i += 2
            else:
                i += 2  # reminderstring <Name> and similar key/value pairs
        cur.variants.append(_Variant(limits=limits, text=clean_markup(body), handlers=handlers))

    return _Scope(name=name, parent=parent, blocks=blocks, index=index)


def _apply_handler(vals: List[Dict], key: str, idx: int) -> None:
    if idx < 1 or idx > len(vals):
        return
    v = vals[idx - 1]
    x = v["v"]
    simple_div = {
        "divide_by_three": 3,
        "divide_by_four": 4,
        "divide_by_five": 5,
        "divide_by_six": 6,
        "divide_by_twelve": 12,
        "divide_by_twenty": 20,
        "divide_by_fifty": 50,
        "divide_by_one_hundred": 100,
        "divide_by_one_thousand": 1000,
        "milliseconds_to_seconds": 1000,
    }
    rounded_div = {
        "divide_by_two_0dp": (2, 0),
        "divide_by_ten_0dp": (10, 0),
        "divide_by_ten_1dp": (10, 1),
        "divide_by_ten_1dp_if_required": (10, 1),
        "divide_by_fifteen_0dp": (15, 0),
        "divide_by_one_hundred_0dp": (100, 0),
        "divide_by_one_hundred_1dp": (100, 1),
        "divide_by_one_hundred_2dp": (100, 2),
        "divide_by_one_hundred_2dp_if_required": (100, 2),
        "divide_by_ten_thousand_1dp": (10000, 1),
        "per_minute_to_per_second_0dp": (60, 0),
        "per_minute_to_per_second_1dp": (60, 1),
        "per_minute_to_per_second_2dp": (60, 2),
        "per_minute_to_per_second_2dp_if_required": (60, 2),
        "milliseconds_to_seconds_0dp": (1000, 0),
        "milliseconds_to_seconds_1dp": (1000, 1),
        "milliseconds_to_seconds_2dp": (1000, 2),
        "milliseconds_to_seconds_2dp_if_required": (1000, 2),
    }
    multipliers = {
        "double": 2,
        "times_one_point_five": 1.5,
        "multiply_by_four": 4,
        "multiply_by_ten": 10,
        "times_twenty": 20,
        "multiply_by_one_hundred": 100,
        "30%_of_value": 0.3,
        "60%_of_value": 0.6,
    }
    if key == "negate":
        v["v"] = -x
    elif key == "negate_and_double":
        v["v"] = -2 * x
    elif key == "invert_chance":
        v["v"] = 100 - x
    elif key in simple_div:
        v["v"], v["fmt"] = x / simple_div[key], "g"
    elif key in rounded_div:
        div, places = rounded_div[key]
        v["v"] = _round(x / div, places)
        v["fmt"] = "g" if places else "d"
    elif key == "per_minute_to_per_second":
        v["v"], v["fmt"] = math.floor(x / 60 * 10) / 10, "g"
    elif key == "milliseconds_to_seconds_halved":
        v["v"], v["fmt"] = x / 2000, "g"
    elif key == "deciseconds_to_seconds":
        v["v"], v["fmt"] = x / 10, ".2f"
    elif key == "divide_by_one_hundred_and_negate":
        v["v"], v["fmt"] = -x / 100, "g"
    elif key == "divide_by_twenty_then_double_0dp":
        v["v"] = _round(x / 20) * 2
    elif key == "multiply_by_four_and_negate":
        v["v"] = -4 * x
    elif key in multipliers:
        v["v"] = x * multipliers[key]
        if not float(v["v"]).is_integer():
            v["fmt"] = "g"
    elif key == "plus_two_hundred":
        v["v"] = x + 200
    elif key == "add_one":
        v["v"] = x + 1
    elif key == "subtract_one":
        v["v"] = x - 1
    elif key == "multiplicative_damage_modifier":
        v["v"] = 100 + x
    elif key == "multiplicative_permyriad_damage_modifier":
        v["v"], v["fmt"] = 100 + x / 100, "g"
    elif key == "one_hundred_divide_by_value" and x:
        v["v"], v["fmt"] = _round(100 / x, 2), "g"
    # unknown handlers (lookup-table formatters etc.) leave the raw value


def _fmt(value: float, fmt: str, sign: str = "") -> str:
    if fmt == "d":
        out = f"{int(_round(value)):{sign}d}" if sign else str(int(_round(value)))
    elif fmt == ".2f":
        out = f"{value:{sign}.2f}"
    else:  # %g, Lua-style (6 significant digits)
        out = f"{value:{sign}g}"
    return out


def _matches(variant: _Variant, values: List[int]) -> bool:
    for (lo, hi), val in zip(variant.limits, values):
        if lo == "!":
            if val == hi:
                return False
            continue
        if hi != "#" and val > hi:
            return False
        if lo != "#" and val < lo:
            return False
    return True


class CsdRenderer:
    """Renders stat dicts to English tooltip lines using raw .csd files."""

    def __init__(self, statdesc_dir: Path):
        self.dir = Path(statdesc_dir)
        self._scopes: Dict[str, _Scope] = {}

    def _scope(self, name: str) -> Optional[_Scope]:
        name = name.lower()
        if name in self._scopes:
            return self._scopes[name]
        path = self.dir / f"{name}.csd"
        if not path.exists():
            return None
        raw = path.read_bytes()
        text = raw.decode("utf-16-le" if raw[1:2] == b"\x00" or raw[:2] == b"\xff\xfe" else "utf-8")
        scope = _parse_csd(text.lstrip("﻿"), name)
        self._scopes[name] = scope
        return scope

    def _chain(self, name: str) -> List[_Scope]:
        """Scope list child-first: [passive_skill, stat_descriptions]."""
        chain: List[_Scope] = []
        seen = set()
        cur = self._scope(name)
        while cur is not None and cur.name not in seen:
            chain.append(cur)
            seen.add(cur.name)
            cur = self._scope(cur.parent) if cur.parent else None
        return chain

    def render(
        self, stats: Dict[str, int], scope: str = "passive_skill_stat_descriptions"
    ) -> Tuple[List[str], List[str]]:
        """Render stats -> (lines, undescribed_stat_ids)."""
        chain = self._chain(scope)
        picked: Dict[Tuple[int, int], _Block] = {}
        undescribed: List[str] = []
        for stat_id, value in stats.items():
            if not value:
                continue
            for depth, sc in enumerate(chain):
                bi = sc.index.get(stat_id)
                if bi is not None:
                    block = sc.blocks[bi]
                    if block.variants:
                        picked[(depth, bi)] = block
                    break
            else:
                undescribed.append(stat_id)

        lines: List[str] = []
        # Parent scope (greater depth) first, then file order — tooltip order.
        for (_depth, _bi), block in sorted(picked.items(), key=lambda kv: (-kv[0][0], kv[0][1])):
            raw_vals = [int(stats.get(s, 0)) for s in block.stats]
            variant = next((v for v in block.variants if _matches(v, raw_vals)), None)
            if variant is None:
                continue
            vals = [{"v": rv, "fmt": "d"} for rv in raw_vals]
            for key, idx in variant.handlers:
                _apply_handler(vals, key, idx)

            def sub_indexed(m: re.Match) -> str:
                i = int(m.group(1))
                sign = m.group(2) or ""
                if i >= len(vals):
                    return m.group(0)
                return _fmt(vals[i]["v"], vals[i]["fmt"], sign)

            text = re.sub(r"\{(\d)(?::([+\-]?)d)?\}", sub_indexed, variant.text)
            text = re.sub(
                r"\{(?::([+\-]?)d)?\}",
                lambda m: _fmt(vals[0]["v"], vals[0]["fmt"], m.group(1) or ""),
                text,
            )
            text = text.replace("%%", "%")
            lines.extend(part for part in text.split("\\n") if part)
        return lines, undescribed
