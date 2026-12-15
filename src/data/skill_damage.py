"""
Per-level base damage for active skills, from the game files.

Data flow: grantedeffectstatsetsperlevel.datc64
    -> scripts/extract_gems_datc64_v3.py (overlay)
    -> data/game/skill_gems/skill_gems.json  granted_effect.levels[N].base_damage
    -> this module -> list_all_spells ranking, calculate_character_dps, inspect_spell_gem

base_damage is {stat_id: value}: spell_/secondary_ minimum/maximum_base_<type>_damage
(hit damage) and base_<type>_damage_to_deal_per_minute (damage over time).
Values come from the skill's primary stat set only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

SKILL_GEMS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "game"
    / "skill_gems"
    / "skill_gems.json"
)

_HIT = re.compile(r"^(?:spell|secondary)_(minimum|maximum)_base_(\w+?)_damage$")
_DOT = re.compile(r"^base_(\w+?)_damage_to_deal_per_minute$")


@dataclass
class SkillBaseDamage:
    """Base damage of one skill at one gem level, before any modifiers."""

    effect_id: str
    level: int
    hit: Dict[str, tuple] = field(default_factory=dict)  # type -> (min, max)
    dot_per_second: Dict[str, float] = field(default_factory=dict)  # type -> dps

    @property
    def average_hit(self) -> float:
        return sum((lo + hi) / 2 for lo, hi in self.hit.values())

    @property
    def total_dot_per_second(self) -> float:
        return sum(self.dot_per_second.values())

    @property
    def damage_types(self) -> list:
        return sorted(set(self.hit) | set(self.dot_per_second))


def parse_base_damage(effect_id: str, level: int, base_damage: dict) -> SkillBaseDamage:
    """Group a level's {stat_id: value} into hit ranges and DoT per second."""
    out = SkillBaseDamage(effect_id=effect_id, level=level)
    for stat, value in (base_damage or {}).items():
        m = _HIT.match(stat)
        if m:
            lo, hi = out.hit.get(m.group(2), (0, 0))
            if m.group(1) == "minimum":
                lo += value
            else:
                hi += value
            out.hit[m.group(2)] = (lo, hi)
            continue
        m = _DOT.match(stat)
        if m:
            out.dot_per_second[m.group(1)] = out.dot_per_second.get(m.group(1), 0) + value / 60
    return out


@lru_cache(maxsize=1)
def _levels_by_effect() -> Dict[str, dict]:
    if not SKILL_GEMS_PATH.exists():
        return {}
    with open(SKILL_GEMS_PATH, "r", encoding="utf-8") as f:
        gems = json.load(f).get("skill_gems", [])
    out: Dict[str, dict] = {}
    for gem in gems:
        ge = gem.get("granted_effect") or {}
        if ge.get("effect_id") and ge.get("levels"):
            out.setdefault(ge["effect_id"], ge["levels"])
    return out


def get_base_damage(effect_id: str, level: int = 20) -> Optional[SkillBaseDamage]:
    """Base damage for a granted effect at a gem level, or None if it has none.

    Falls back to the highest level present when ``level`` is above the
    skill's maximum.
    """
    levels = _levels_by_effect().get(effect_id)
    if not levels:
        return None
    key = str(level)
    if key not in levels:
        numeric = sorted(int(k) for k in levels if str(k).isdigit())
        below = [n for n in numeric if n <= level]
        if not below:
            return None
        key = str(below[-1])
    entry = levels.get(key) or {}
    if not entry.get("base_damage"):
        return None
    return parse_base_damage(effect_id, int(key), entry["base_damage"])
