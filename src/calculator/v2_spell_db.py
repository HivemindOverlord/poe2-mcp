"""
Spell base-stats lookup against data/game/skill_gems/skill_gems_v2.json.

Bridges the rich v2 extraction (PR #125, Issue #119) to the SpellStats
dataclass consumed by SpellDPSCalculator. Lets calculate_character_dps
cover ~1,249 spells instead of the 3 hardcoded ones in SPELL_DATABASE.

Lightweight module - no SQLAlchemy, no MCP imports - so unit tests run
without paying the gem_synergy_calculator / mcp_server import cost.

Heuristics, not perfect translation: the v2 statSet schema is rich but
heterogeneous, and not every spell stores its base damage in the same
positions. This module covers the common spell pattern where the first
two stats in `statSets[0].stats` are spell_minimum_base_X_damage /
spell_maximum_base_X_damage. Spells with other layouts (channeled
attacks, percent-of-weapon, etc.) return None - the caller should fall
back to its existing SPELL_DATABASE or accept a spell_stats override.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..data.shared_json import load_shared_json

logger = logging.getLogger(__name__)


# Damage-type tags from PoB's skillTypes table that map to a single
# canonical damage type for the SpellStats.damage_types field.
SKILLTYPE_TO_DAMAGE_TYPE: Dict[str, str] = {
    "Cold": "cold",
    "Fire": "fire",
    "Lightning": "lightning",
    "Chaos": "chaos",
    "Physical": "physical",
}


def _skill_gems_v2_path() -> Path:
    """Resolve data/game/skill_gems/skill_gems_v2.json relative to repo root."""
    # src/calculator/v2_spell_db.py -> repo root
    return (
        Path(__file__).resolve().parent.parent.parent
        / "data"
        / "game"
        / "skill_gems"
        / "skill_gems_v2.json"
    )


# Module-level cache so repeated lookups don't re-read the 7.9 MB file.
_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _load_v2_skills() -> Dict[str, Dict[str, Any]]:
    """Read skill_gems_v2.json once and cache. Returns {} on any failure."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    p = _skill_gems_v2_path()
    if not p.exists():
        _CACHE = {}
        return _CACHE
    try:
        data = load_shared_json(p)
        _CACHE = data.get("skills", {}) or {}
    except Exception as e:
        logger.warning(f"Failed to load skill_gems_v2.json: {e}")
        _CACHE = {}
    return _CACHE


_HIT_MINIMUM = re.compile(r"^(?:spell|secondary)_minimum_base_\w+_damage$")
_HIT_MAXIMUM = re.compile(r"^(?:spell|secondary)_maximum_base_\w+_damage$")


def skill_by_id(skill_id: str) -> Dict[str, Any]:
    """The record with exactly this game id ("SupportForkPlayer"), else {}."""
    return _load_v2_skills().get(skill_id) or {}


def _find_skill(
    needle: str, skills: Dict[str, Dict[str, Any]]
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Look up a skill by display name or skill_id (case-insensitive)."""
    if not needle:
        return None
    n = needle.strip().lower()
    # Exact name match first. Monsters, uniques and supports have their own copies of
    # some skills (five are called Spark): the gem a player socks in is "<Name>Player".
    named = [sid for sid, rec in skills.items() if (rec.get("name") or "").lower() == n]
    if named:
        own_gem = re.sub(r"[^a-z0-9]", "", n) + "player"
        best = min(named, key=lambda sid: (sid.lower() != own_gem, "Player" not in sid))
        return best, skills[best]
    # Exact id match
    if needle in skills:
        return needle, skills[needle]
    for sid, rec in skills.items():
        if sid.lower() == n:
            return sid, rec
    # Substring on name
    for sid, rec in skills.items():
        if n in (rec.get("name") or "").lower():
            return sid, rec
    return None


def _derive_damage_types(skill_record: Dict[str, Any]) -> List[str]:
    """Extract canonical damage-type strings from a v2 record's skillTypes."""
    types = skill_record.get("skillTypes")
    out: List[str] = []
    if isinstance(types, list):
        for t in types:
            mapped = SKILLTYPE_TO_DAMAGE_TYPE.get(t)
            if mapped and mapped not in out:
                out.append(mapped)
    elif isinstance(types, dict):
        for k in types.keys():
            mapped = SKILLTYPE_TO_DAMAGE_TYPE.get(k)
            if mapped and mapped not in out:
                out.append(mapped)
    return out


def _derive_damage_range(
    statset: Dict[str, Any], level_index: int
) -> Optional[Tuple[float, float]]:
    """Try to pull (min, max) base damage from a statSet's per-level entry.

    The common spell pattern is:
        statSets[0].stats = ["spell_minimum_base_X_damage", "spell_maximum_base_X_damage", ...]
        statSets[0].levels[N] = {"1": <min>, "2": <max>, ...other positional stats...}

    where the "1" / "2" string keys are the stringified Lua positional
    indices that pair with the stats string list. Returns None when the
    layout doesn't match (caller falls back to SPELL_DATABASE or
    spell_stats override).
    """
    stats_list = statset.get("stats")
    if not isinstance(stats_list, list) or len(stats_list) < 2:
        return None

    # Confirm first two stats look like the spell-damage pair
    s0 = (stats_list[0] or "").lower()
    s1 = (stats_list[1] or "").lower()
    # Only the skill's own hit: buffs such as Charged Staff carry a pair for the
    # attack damage they add, which is not a spell hit.
    if not (_HIT_MINIMUM.match(s0) and _HIT_MAXIMUM.match(s1)):
        return None

    levels = statset.get("levels")
    if not isinstance(levels, list) or not levels:
        return None
    idx = max(0, min(level_index, len(levels) - 1))
    entry = levels[idx]
    if not isinstance(entry, dict):
        return None
    try:
        dmin = float(entry["1"])
        dmax = float(entry["2"])
    except (KeyError, ValueError, TypeError):
        return None
    return dmin, dmax


def get_v2_skill_record(spell_name: str) -> Optional[Dict[str, Any]]:
    """Return the FULL v2 record for a spell, or None when unresolved.

    Where resolve_spell_from_v2 derives a flat SpellStats-kwargs dict
    for the DPS calculator, this returns the raw record: castTime,
    skillTypes, qualityStats, the full levels[] array, and statSets[]
    with their constantStats + per-level damage arrays.

    Used by inspect_spell_gem to surface the rich v2 data when a spell
    is present in the canonical extraction. Returns None when the v2
    file is absent or the spell can't be resolved by name/skill_id/
    substring (matching the lookup semantics of resolve_spell_from_v2).
    """
    skills = _load_v2_skills()
    if not skills:
        return None
    found = _find_skill(spell_name, skills)
    if not found:
        return None
    skill_id, record = found
    # Return a copy with the resolved skill_id stamped on so callers
    # don't lose the key context after the lookup.
    out = dict(record)
    out["_v2_skill_id"] = skill_id
    return out


def trigger_note(skill_name: Optional[str]) -> str:
    """A warning for a main skill that something else sets off; "" for one the player uses."""
    record = get_v2_skill_record(skill_name) if skill_name else None
    if not record or (record.get("name") or "").lower() != skill_name.strip().lower():
        return ""
    if "Triggered" not in (record.get("skillTypes") or []):
        return ""
    return (
        f"{record['name']} is triggered, not used by you. Its DPS assumes it keeps triggering: "
        "check what sets it off. If that is a kill, the real number against a single boss is "
        "far lower, and another skill may be the one to improve."
    )


def resolve_spell_from_v2(spell_name: str, gem_level: int = 20) -> Optional[Dict[str, Any]]:
    """Look up a spell in skill_gems_v2.json and derive SpellStats-shaped dict.

    Args:
        spell_name: User-supplied spell name (e.g. "Ice Nova") or skill_id.
        gem_level: 1-indexed gem level. Defaults to 20 (PoB's "natural max"
            for most player skills).

    Returns:
        Dict with the same shape as SpellStats's __init__ kwargs, suitable
        for ``SpellStats(**resolve_spell_from_v2(...))``:

          {name, base_damage_min, base_damage_max, damage_effectiveness,
           base_crit_chance, base_cast_time, damage_types,
           base_damage_by_type, cooldown,
           _v2_meta: {skill_id, statset_label, gem_level, source}}

        Returns None when:
          - skill_gems_v2.json is absent (extractor hasn't run)
          - spell_name doesn't resolve to any record
          - the spell's statSet layout doesn't match the
            min/max-damage-pair pattern this helper handles
    """
    skills = _load_v2_skills()
    if not skills:
        return None

    found = _find_skill(spell_name, skills)
    if not found:
        return None
    skill_id, record = found

    statsets = record.get("statSets")
    if not isinstance(statsets, list) or not statsets:
        return None

    # gem_level is 1-indexed; level array is 0-indexed.
    level_idx = max(0, gem_level - 1)

    try:
        from src.data.skill_damage import get_base_damage, get_damage_parts
    except ImportError:  # pragma: no cover - package-relative import
        from ..data.skill_damage import get_base_damage, get_damage_parts

    labels = {n: ss.get("label") or f"Set {n}" for n, ss in enumerate(statsets, 1)}
    other_hits = []
    base_damage_by_type = None
    game = get_base_damage(skill_id, gem_level)
    if game and game.hit:
        # Game-file base damage, all damage types of the hit summed.
        dmin = float(sum(lo for lo, _ in game.hit.values()))
        dmax = float(sum(hi for _, hi in game.hit.values()))
        statset_label = labels.get(game.hit_part, f"Set {game.hit_part}")
        # The types the hit really deals, largest first: the calculator resists
        # by the first one. skillTypes also lists types a skill can only gain
        # (Spark is tagged Cold) or deals elsewhere.
        damage_types = sorted(game.hit, key=lambda dtype: -sum(game.hit[dtype]))
        base_damage_by_type = {dtype: (lo + hi) / 2 for dtype, (lo, hi) in game.hit.items()}
        other_hits = [
            {
                "label": labels.get(n, f"Set {n}"),
                "min": sum(lo for lo, _ in part.hit.values()),
                "max": sum(hi for _, hi in part.hit.values()),
            }
            for n, part in get_damage_parts(skill_id, gem_level)
            if part.hit and n != game.hit_part
        ]
        damage_source = (
            "data/game/skill_gems/skill_gems.json base_damage "
            "(grantedeffectstatsetsperlevel.datc64)"
        )
    else:
        pairs = ((n, _derive_damage_range(ss, level_idx)) for n, ss in enumerate(statsets, 1))
        found_pair = next(((n, pair) for n, pair in pairs if pair is not None), None)
        if found_pair is None:
            return None
        number, (dmin, dmax) = found_pair
        statset_label = labels[number]
        damage_types = _derive_damage_types(record)
        damage_source = "data/game/skill_gems/skill_gems_v2.json (PoB oracle, first damage pair)"

    skill_types = record.get("skillTypes") or []
    stat_names = [
        stat[0] if isinstance(stat, list) else stat
        for ss in statsets
        for stat in [*(ss.get("constantStats") or []), *(ss.get("stats") or [])]
    ]

    # crit chance and cooldown live on the gem-level entry (record.levels[N].critChance)
    base_crit_chance = 0.0
    cooldown = 0.0
    record_levels = record.get("levels")
    if isinstance(record_levels, list) and record_levels:
        idx = max(0, min(level_idx, len(record_levels) - 1))
        lvl_entry = record_levels[idx]
        if isinstance(lvl_entry, dict):
            cooldown = float(lvl_entry.get("cooldown") or 0)
            try:
                base_crit_chance = float(lvl_entry.get("critChance", 0) or 0)
            except (ValueError, TypeError):
                base_crit_chance = 0.0

    base_cast_time = float(record.get("castTime") or 1.0)

    # damage_effectiveness: not directly in v2 schema; PoB uses
    # baseEffectiveness as a damage-scaling multiplier applied alongside
    # this. Default to 1.0 here and let the caller override if they need
    # a different effective ratio.
    damage_effectiveness = 1.0

    return {
        "name": record.get("name") or spell_name,
        "base_damage_min": dmin,
        "base_damage_max": dmax,
        "damage_effectiveness": damage_effectiveness,
        "base_crit_chance": base_crit_chance,
        "base_cast_time": base_cast_time,
        "damage_types": damage_types,
        "base_damage_by_type": base_damage_by_type,
        "cooldown": cooldown,
        "_v2_meta": {
            "skill_id": skill_id,
            "statset_label": statset_label,
            "other_hits": other_hits,
            "is_channelled": "Channel" in skill_types,
            "is_triggered": "Triggered" in skill_types,
            "uses_corpse_life": any(str(s).startswith("corpse_explosion_") for s in stat_names),
            "gem_level": gem_level,
            "source": "data/game/skill_gems/skill_gems_v2.json",
            "damage_source": damage_source,
        },
    }
