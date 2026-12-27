"""Gem stats in the game's own words, from the stat descriptions the data release ships.

``{"support_steel_infusion_elemental_damage_+%_final": -50}`` becomes "Supported Skills deal
50% less Elemental Damage". The raw .csd files are not part of the release, so this feeds
data/game/stat_descriptions/*.json to the renderer that reads those files.

Many gem lines have no number ("Supported Skills cannot deal Critical Hits"). support_gems.json
leaves those out; skill_gems_v2.json has them in the skill's stat list.

Data flow: support_gems.json effects + stats without a number -> support_lines() -> replies
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from .parsers import csd_renderer as csd
except ImportError:  # direct execution
    from src.parsers import csd_renderer as csd

logger = logging.getLogger(__name__)

DESCRIPTIONS = Path(__file__).resolve().parent.parent / "data" / "game" / "stat_descriptions"

# Gems have their own wording for many stats; the general file covers the rest.
_FILES = ("gem_stat_descriptions", "skill_stat_descriptions", "stat_descriptions")


def _scope(name: str, parent: Optional[str], records: List[Dict[str, Any]]) -> csd._Scope:
    blocks, index = [], {}
    for order, record in enumerate(records):
        block = csd._Block(stats=list(record.get("stat_ids") or []), order=order)
        for variant in record.get("variants") or []:
            qualifier = variant.get("qualifier") or ""
            if "gem_quality" in qualifier:
                continue
            block.variants.append(
                csd._Variant(
                    limits=[csd._parse_limit(token) for token in variant.get("ranges") or []],
                    text=csd.clean_markup(variant.get("template") or ""),
                    handlers=csd._handler_pairs(variant.get("handlers") or []),
                    table_only="table_only" in qualifier,
                )
            )
        blocks.append(block)
        for stat_id in block.stats:
            index[stat_id] = order
    return csd._Scope(name=name, parent=parent, blocks=blocks, index=index)


class GemWording(csd.CsdRenderer):
    """The .csd renderer, reading the JSON copies of those files."""

    def _scope(self, name: str) -> Optional[csd._Scope]:
        if name not in self._scopes:
            try:
                text = (self.dir / f"{name}.json").read_text(encoding="utf-8")
                records = json.loads(text).get("descriptions") or []
            except (OSError, ValueError) as e:
                logger.warning(f"gem wording: cannot read {name}.json: {e}")
                records = []
            position = _FILES.index(name)
            parent = _FILES[position + 1] if position + 1 < len(_FILES) else None
            self._scopes[name] = _scope(name, parent, records)
        return self._scopes[name]

    def lines(self, stats: Dict[str, Any], start: str) -> Tuple[List[str], Dict[str, Any]]:
        """(lines in the game's words, the stats that have none)."""
        whole = {k: int(v) for k, v in stats.items() if float(v).is_integer()}
        lines: List[str] = []
        for line in self.render(whole, start, join_wrapped=True)[0]:
            if lines and lines[-1].endswith(
                (" deal", " have", " gain", " Supported")
            ):  # wrapped before a number
                line = f"{lines.pop()} {line}"
            lines.append(line)
        left = {k: v for k, v in stats.items() if k not in whole}
        for stat_id, value in whole.items():
            # A block can describe several stats, so ask with all of them present
            block = self._block(stat_id, start)
            together = {s: whole[s] for s in (block.stats if block else []) if s in whole}
            if not self.render(together or {stat_id: value}, start)[0]:
                left[stat_id] = stats[stat_id]
        return lines, left

    def _block(self, stat_id: str, start: str) -> Optional[csd._Block]:
        for scope in self._chain(start):
            if stat_id in scope.index:
                return scope.blocks[scope.index[stat_id]]
        return None


_SHARED: Dict[Path, GemWording] = {}


def _wording() -> GemWording:
    if DESCRIPTIONS not in _SHARED:
        _SHARED[DESCRIPTIONS] = GemWording(DESCRIPTIONS)
    return _SHARED[DESCRIPTIONS]


def switches(stat_set: Dict[str, Any]) -> Dict[str, int]:
    """A skill's stats without a number, as {stat: 1}.

    ``stats`` lists the ones with a value per level first; a level names them "1", "2", ...
    """
    levels = stat_set.get("levels") or [{}]
    first = next(iter(levels.values())) if isinstance(levels, dict) else levels[0]
    valued = sum(1 for key in first if str(key).isdigit())
    fixed = {pair[0] for pair in stat_set.get("constantStats") or []}
    return {stat: 1 for stat in (stat_set.get("stats") or [])[valued:] if stat not in fixed}


def support_effect_lines(support: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    """Everything a support gem does: (lines in the game's words, numbers without any)."""
    try:
        from .calculator.v2_spell_db import skill_by_id
    except ImportError:  # direct execution
        from src.calculator.v2_spell_db import skill_by_id
    effects = support.get("effects") or {}
    sets = skill_by_id(support.get("id") or "").get("statSets") or [{}]
    lines, left = support_lines({**switches(sets[0]), **effects})
    # A switch without wording is internal (visuals, targeting), so only numbers are kept.
    return [line for line in lines if "DNT" not in line], {
        stat: value for stat, value in left.items() if stat in effects
    }


def support_lines(effects: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    """A support gem's effects: (lines in the game's words, stats without any)."""
    return _wording().lines(effects, _FILES[0])


def skill_lines(stats: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    """The same for a skill's own stats, so without "Supported Skills" in the text."""
    return _wording().lines(stats, _FILES[1])
