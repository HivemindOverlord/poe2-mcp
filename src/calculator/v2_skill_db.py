"""
Resolve 1.0 active skills (spells and attacks) into SkillBase records.

Reads data/game/skill_gems/skill_gems_v2.json (per-level numbers) and
data/game/skill_gems/skill_gems.json (gem metadata: weapon requirements,
attribute colour, gem type) and produces the inputs v2_damage_model needs.

Data flow:
    gem name / effect id + gem level
      -> SkillSpec  (what the skill is: types, keywords, weapon classes,
                     own damage mods, base multiplier or base damage)
      -> spell_base(spec)            -> SkillBase for spells
      -> attack_base(spec, weapon)   -> SkillBase for attacks, using a
                                        crafted WeaponStats

Only the first statSet (the skill's main hit) is used. Alternate statSets
(Boneshatter's Shockwave, Lightning Arrow's Beam, infused variants) are
conditional and left out; the spec's notes say so.

Lightweight: no MCP or SQLAlchemy imports.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from .v2_damage_model import DAMAGE_TYPES, Mod, SkillBase
from .v2_spell_db import _load_v2_skills
from .v2_stat_translate import skill_keywords, statset_mods, statset_values

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parent.parent.parent
_GEMS_PATH = _REPO / "data" / "game" / "skill_gems" / "skill_gems.json"

# Natural max gem level reachable at character level 80 (gem level 18
# needs level 78; 19 needs 84 in the 1.0 tables).
DEFAULT_GEM_LEVEL = 18

MELEE_CLASSES: Tuple[str, ...] = (
    "One Hand Mace",
    "Two Hand Mace",
    "Warstaff",
    "One Hand Sword",
    "Two Hand Sword",
    "One Hand Axe",
    "Two Hand Axe",
    "Spear",
    "Dagger",
    "Claw",
    "Flail",
    "Talisman",
)
RANGED_CLASSES: Tuple[str, ...] = ("Bow", "Crossbow")
MARTIAL_CLASSES: Tuple[str, ...] = MELEE_CLASSES + RANGED_CLASSES

# skill_gems.json weapon_requirements wording -> base_items item_class
_REQ_ALIASES: Dict[str, Tuple[str, ...]] = {
    "Quarterstaff": ("Warstaff",),
    "Any Martial Weapon": MARTIAL_CLASSES,
    "Any Melee Martial Weapon": MELEE_CLASSES,
    "Any non-Talisman Melee Martial Weapon": tuple(c for c in MELEE_CLASSES if c != "Talisman"),
    "Any non-Talisman Martial Weapon": tuple(c for c in MARTIAL_CLASSES if c != "Talisman"),
    "Dual Swords": ("One Hand Sword",),
    "Dual Daggers": ("Dagger",),
}
# Requirements we do not model (no weapon damage source / shield skills).
_UNMODELLED_REQS = {"Unarmed", "Any Shield", "Armoured Shield"}

_BASE_DMG_RE = re.compile(r"^(spell|secondary)_(minimum|maximum)_base_(\w+?)_damage$")
_CONVERT_RE = re.compile(r"^active_skill_base_physical_damage_%_to_convert_to_(\w+)$")
_IGNORE_RE = re.compile(r"(minimum|maximum)_base_\w+_damage$|_to_convert_to_")

_GEMS: Optional[Dict[str, Dict[str, Any]]] = None


def _load_gem_meta() -> Dict[str, Dict[str, Any]]:
    """effect_id -> gem metadata from skill_gems.json (cached)."""
    global _GEMS
    if _GEMS is not None:
        return _GEMS
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with open(_GEMS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f).get("skill_gems") or []
        for g in raw:
            eid = (g.get("granted_effect") or {}).get("effect_id")
            if eid and eid not in out:
                out[eid] = g
    except Exception as e:  # pragma: no cover - data file missing
        logger.warning(f"Failed to load skill_gems.json: {e}")
    _GEMS = out
    return out


def weapon_classes_for(requirement: Optional[str]) -> Tuple[str, ...]:
    """Map a gem's weapon_requirements text to base_items item classes."""
    if not requirement:
        return ()
    out: List[str] = []
    for part in (p.strip() for p in requirement.split(",")):
        if not part or part in _UNMODELLED_REQS or "&" in part:
            continue
        for cls in _REQ_ALIASES.get(part, (part,)):
            if cls in MARTIAL_CLASSES and cls not in out:
                out.append(cls)
    return tuple(out)


def gem_attribute(meta: Optional[Dict[str, Any]]) -> Optional[str]:
    """Dominant attribute of a gem ("str" / "dex" / "int"), for Gemling levels."""
    req = (meta or {}).get("requirements") or {}
    best = max(("str", "dex", "int"), key=lambda a: req.get(a, 0) or 0)
    return best if (req.get(best) or 0) > 0 else None


@dataclass
class SkillSpec:
    effect_id: str
    name: str
    kind: str  # spell | attack
    gem_level: int
    skill_types: FrozenSet[str]
    keywords: FrozenSet[str]
    use_time: float  # spells: cast time; attacks: unused (weapon decides)
    base_crit: float  # spells only (attacks use the weapon)
    base_damage: Dict[str, Tuple[float, float]]  # spells only
    base_multiplier: float  # attacks: % of weapon damage as a factor
    attack_speed_more: float  # attacks: attackSpeedMultiplier as a factor
    conversion: Dict[str, Dict[str, float]]
    weapon_classes: Tuple[str, ...]
    own_mods: List[Mod]
    gem_meta: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    fake_hit: bool = False  # the listed "hit" only sets burning damage (Flame Wall)


def find_skill(name_or_id: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Find a player skill by gem name or effect id (case-insensitive)."""
    skills = _load_v2_skills()
    if not name_or_id:
        return None
    if name_or_id in skills:
        return name_or_id, skills[name_or_id]
    low = name_or_id.lower()
    meta = _load_gem_meta()
    # Prefer the effect a real gem grants
    for eid, g in meta.items():
        if (g.get("name") or "").lower() == low and eid in skills:
            return eid, skills[eid]
    for eid, rec in skills.items():
        if (rec.get("name") or "").lower() == low and eid.endswith("Player"):
            return eid, rec
    for eid, rec in skills.items():
        if (rec.get("name") or "").lower() == low:
            return eid, rec
    return None


# Gems named after the monster they summon: "Companion: {0}", "Spectre: {0}".
_SUMMON_PREFIXES = ("companion:", "spectre:")

LIVE_POB_HINT = (
    "For its damage, load the build in Path of Building and use pob_get_calcs, "
    "pob_find_best_supports or pob_find_gear_upgrade."
)


def why_no_hit(name_or_id: str) -> str:
    """Why resolve_skill has no hit for a skill the game does have; "" for an unknown name."""
    name = str(name_or_id or "").strip()
    if name.lower().startswith(_SUMMON_PREFIXES):
        types, meta = {"CreatesMinion"}, {}
    else:
        found = find_skill(name)
        if not found:
            return ""
        types = set(found[1].get("skillTypes") or [])
        meta = _load_gem_meta().get(found[0], {})
    if meta.get("gem_type") == "Support":
        return f"'{name}' is a support gem, not a skill with damage of its own."
    if "CreatesMinion" in types:
        return (
            f"'{name}' summons a minion. Any damage is the minion's, which this tool does not "
            f"calculate. {LIVE_POB_HINT}"
        )
    return (
        f"'{name}' is in the 1.0 game data, but without a hit this tool can calculate (it may "
        f"deal damage over time, only buff or curse, or hit through a trap, totem or ammunition). "
        f"{LIVE_POB_HINT}"
    )


def _level_entry(levels: Any, idx: int) -> Dict[str, Any]:
    if isinstance(levels, list) and levels:
        return levels[max(0, min(idx, len(levels) - 1))] or {}
    return {}


def resolve_skill(name_or_id: str, gem_level: int = DEFAULT_GEM_LEVEL) -> Optional[SkillSpec]:
    """Build a SkillSpec for a spell or attack; None if it has no hit."""
    found = find_skill(name_or_id)
    if not found:
        return None
    eid, rec = found
    types = frozenset(rec.get("skillTypes") or [])
    sets = rec.get("statSets") or []
    if not sets:
        return None
    ss = sets[0]
    idx = max(0, int(gem_level) - 1)
    lvl = _level_entry(rec.get("levels"), idx)
    ss_lvl = _level_entry(ss.get("levels"), idx)
    vals = statset_values(ss, idx)
    kws = skill_keywords(types, ss.get("baseFlags"))
    # Area and Projectile types cover the whole gem, but this part's hit may be neither:
    # Ember Fusillade's projectile (before its explosion), Falling Thunder's slam
    flags, stat_ids = ss.get("baseFlags") or {}, ss.get("stats") or []
    for keyword, flag, stat_id in (
        ("Area", "area", "is_area_damage"),
        ("Projectile", "projectile", "base_is_projectile"),
    ):
        if not flags.get(flag) and stat_id not in stat_ids:
            kws -= {keyword}
    meta = _load_gem_meta().get(eid, {})
    notes: List[str] = []
    if len(sets) > 1:
        notes.append(
            "Uses the main hit ('%s'); other parts (%s) are conditional and not counted."
            % (
                ss.get("label") or rec.get("name"),
                ", ".join(s.get("label") or "?" for s in sets[1:]),
            )
        )

    own, _skipped = statset_mods(
        ss,
        idx,
        set(types),
        vs_unique=True,
        source=rec.get("name") or eid,
        ignore=[s for s in vals if _IGNORE_RE.search(s)],
    )

    conversion: Dict[str, Dict[str, float]] = {}
    for sid, v in vals.items():
        m = _CONVERT_RE.match(sid)
        if m and m.group(1) in DAMAGE_TYPES:
            conversion.setdefault("physical", {})[m.group(1)] = v

    if "Attack" in kws:
        mult = ss_lvl.get("baseMultiplier", lvl.get("baseMultiplier"))
        if mult is None:
            return None
        aspd = lvl.get("attackSpeedMultiplier", ss_lvl.get("attackSpeedMultiplier", 0)) or 0
        return SkillSpec(
            effect_id=eid,
            name=rec.get("name") or eid,
            kind="attack",
            gem_level=int(gem_level),
            skill_types=types,
            keywords=kws,
            use_time=1.0,
            base_crit=0.0,
            base_damage={},
            base_multiplier=float(mult),
            attack_speed_more=1.0 + float(aspd) / 100.0,
            conversion=conversion,
            weapon_classes=weapon_classes_for(meta.get("weapon_requirements")),
            own_mods=own,
            gem_meta=meta,
            notes=notes,
        )

    if "Spell" not in kws:
        return None
    dmg: Dict[str, List[float]] = {}
    for sid, v in vals.items():
        m = _BASE_DMG_RE.match(sid)
        if m and m.group(1) == "spell" and m.group(3) in DAMAGE_TYPES:
            pair = dmg.setdefault(m.group(3), [0.0, 0.0])
            pair[0 if m.group(2) == "minimum" else 1] = v
    base = {t: (a, b) for t, (a, b) in dmg.items() if b > 0}
    if not base:
        return None
    crit = ss_lvl.get("critChance", lvl.get("critChance", 0)) or 0
    return SkillSpec(
        effect_id=eid,
        name=rec.get("name") or eid,
        kind="spell",
        gem_level=int(gem_level),
        skill_types=types,
        keywords=kws,
        use_time=float(rec.get("castTime") or 1.0),
        base_crit=float(crit),
        base_damage=base,
        fake_hit=bool(flags.get("fakeHit")),
        base_multiplier=1.0,
        attack_speed_more=1.0,
        conversion=conversion,
        weapon_classes=(),
        own_mods=own,
        gem_meta=meta,
        notes=notes,
    )


def spell_base(spec: SkillSpec) -> SkillBase:
    return SkillBase(
        name=spec.name,
        kind="spell",
        keywords=spec.keywords,
        base_damage=dict(spec.base_damage),
        use_time=spec.use_time,
        base_crit=spec.base_crit,
        added_effectiveness=0.0,  # flat added damage on gear is attack-only in 1.0 mods
        conversion=spec.conversion,
        skill_types=spec.skill_types,
        gem_level=spec.gem_level,
        notes=list(spec.notes),
    )


@dataclass
class WeaponStats:
    """A weapon after its local mods (see weapon_crafter)."""

    item_class: str
    base_name: str
    damage: Dict[str, Tuple[float, float]]  # local, per hit
    attack_time: float  # seconds, after local attack speed
    crit_chance: float  # percent, after local increased crit
    crit_bonus_base: float  # extra +% crit damage bonus from local mods
    global_mods: List[Mod] = field(default_factory=list)
    gem_levels: List[Mod] = field(default_factory=list)
    affixes: List[str] = field(default_factory=list)


def attack_base(spec: SkillSpec, weapon: WeaponStats) -> SkillBase:
    """An attack's SkillBase: weapon damage x skill multiplier."""
    m = spec.base_multiplier
    return SkillBase(
        name=spec.name,
        kind="attack",
        keywords=spec.keywords,
        base_damage={t: (a * m, b * m) for t, (a, b) in weapon.damage.items()},
        use_time=weapon.attack_time / max(spec.attack_speed_more, 1e-6),
        base_crit=weapon.crit_chance,
        added_effectiveness=m,
        conversion=spec.conversion,
        skill_types=spec.skill_types,
        gem_level=spec.gem_level,
        notes=list(spec.notes),
    )


def attr_keywords(spec: SkillSpec) -> FrozenSet[str]:
    """Extra keywords so Gemling per-attribute gem levels can match."""
    a = gem_attribute(spec.gem_meta)
    return frozenset({"Attr" + a.capitalize()}) if a else frozenset()


def list_player_hit_skills() -> List[Tuple[str, Dict[str, Any]]]:
    """Every effect a real active gem grants (from skill_gems.json)."""
    skills = _load_v2_skills()
    out = []
    for eid, g in _load_gem_meta().items():
        if g.get("gem_type") in ("Attack", "Spell") and eid in skills:
            out.append((eid, g))
    return out


__all__ = [
    "DEFAULT_GEM_LEVEL",
    "MARTIAL_CLASSES",
    "SkillSpec",
    "WeaponStats",
    "attack_base",
    "attr_keywords",
    "find_skill",
    "gem_attribute",
    "list_player_hit_skills",
    "resolve_skill",
    "spell_base",
    "weapon_classes_for",
    "why_no_hit",
]
