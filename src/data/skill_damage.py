"""
Per-level base damage for active skills, from the game files.

Data flow: grantedeffectstatsetsperlevel.datc64
    -> scripts/extract_gems_datc64_v3.py (overlay)
    -> data/game/skill_gems/skill_gems.json  granted_effect.levels[N].base_damage
    -> this module -> list_all_spells ranking, calculate_character_dps, inspect_spell_gem

base_damage is {stat_id: value}: spell_/secondary_ minimum/maximum_base_<type>_damage
(hit damage) and base_<type>_damage_to_deal_per_minute (damage over time).
A skill has one or more parts (stat sets): base_damage is part 1 and
levels[N].stat_set_damage holds the later ones. The hit is the first part that
has one (Chayula's Grasp only hits in part 2). Damage over time counts every
part, since skills such as Essence Drain keep their DoT in a later one.

Gemless granted skills (data/game/skill_gems/granted_skills.json: support-,
item- and ascendancy-granted effects such as Dark Consequences) resolve here
too, by effect id.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SKILL_GEMS_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "game"
    / "skill_gems"
    / "skill_gems.json"
)
GRANTED_SKILLS_PATH = SKILL_GEMS_PATH.with_name("granted_skills.json")

_HIT = re.compile(r"^(?:spell|secondary)_(minimum|maximum)_base_(\w+?)_damage$")
_DOT = re.compile(r"^base_(\w+?)_damage_to_deal_per_minute$")


@dataclass
class SkillBaseDamage:
    """Base damage of one skill at one gem level, before any modifiers."""

    effect_id: str
    level: int
    hit: Dict[str, tuple] = field(default_factory=dict)  # type -> (min, max)
    dot_per_second: Dict[str, float] = field(default_factory=dict)  # type -> dps
    hit_part: int = 1  # 1-based stat set the hit comes from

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
def load_granted_skills() -> list:
    """Records of data/game/skill_gems/granted_skills.json ([] if absent)."""
    if not GRANTED_SKILLS_PATH.exists():
        return []
    with open(GRANTED_SKILLS_PATH, "r", encoding="utf-8") as f:
        return json.load(f).get("granted_skills", [])


@lru_cache(maxsize=1)
def _levels_by_effect() -> Dict[str, dict]:
    gems: list = []
    if SKILL_GEMS_PATH.exists():
        with open(SKILL_GEMS_PATH, "r", encoding="utf-8") as f:
            gems = json.load(f).get("skill_gems", [])
    out: Dict[str, dict] = {}
    for gem in list(gems) + load_granted_skills():
        ge = gem.get("granted_effect") or {}
        if ge.get("effect_id") and ge.get("levels"):
            out.setdefault(ge["effect_id"], ge["levels"])
    return out


def level_key(levels: dict, level: int) -> Optional[str]:
    """The key of ``levels`` to use for gem ``level``: exact, else the highest
    level at or below it. None when every level is above it."""
    key = str(level)
    if key in levels:
        return key
    below = [n for n in (int(k) for k in levels if str(k).isdigit()) if n <= level]
    return str(max(below)) if below else None


def get_damage_parts(effect_id: str, level: int = 20) -> List[Tuple[int, SkillBaseDamage]]:
    """Every part of a skill that deals damage, as (1-based part number, damage)."""
    levels = _levels_by_effect().get(effect_id) or {}
    key = level_key(levels, level)
    if key is None:
        return []
    entry = levels.get(key) or {}
    raw = {1: entry.get("base_damage") or {}}
    raw.update({int(n): dmg for n, dmg in (entry.get("stat_set_damage") or {}).items()})
    parts = [(n, parse_base_damage(effect_id, int(key), raw[n])) for n in sorted(raw)]
    return [(n, dmg) for n, dmg in parts if dmg.hit or dmg.dot_per_second]


def get_base_damage(effect_id: str, level: int = 20) -> Optional[SkillBaseDamage]:
    """Base damage for a granted effect at a gem level, or None if it has none.

    Falls back to the highest level present when ``level`` is above the
    skill's maximum.
    """
    parts = get_damage_parts(effect_id, level)
    if not parts:
        return None
    out = SkillBaseDamage(effect_id=effect_id, level=parts[0][1].level)
    for number, part in parts:
        # Only the first hit: the others are alternative or secondary hits
        # (shards, explosions) and would double-count.
        if part.hit and not out.hit:
            out.hit, out.hit_part = part.hit, number
        for dtype, dps in part.dot_per_second.items():
            out.dot_per_second[dtype] = out.dot_per_second.get(dtype, 0) + dps
    return out
