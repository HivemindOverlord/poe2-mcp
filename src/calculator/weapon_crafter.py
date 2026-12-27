"""
Best-case crafted weapon for a skill, from the 1.0 base item and mod data.

Data:
    data/game/base_items/base_items.json  -> weapon bases (damage, speed, crit)
    data/game/mods/mods.json              -> affix tiers (stats, level, group)
    data/game/mods/spawn_tags.json        -> which item tags can roll a mod

Data flow:
    item class -> class tags (CLASS_TAGS)
      -> rollable affixes (first matching spawn tag decides, PoE rules),
         capped at MAX_MOD_LEVEL, best tier per mod group, midpoint rolls
      -> every 3-prefix + 3-suffix set (distinct groups) on the strongest
         bases of the class
      -> WeaponStats: local damage / speed / crit after local mods, plus the
         weapon's global mods (e.g. +skill levels, spell "more" on staves)
      -> scored by the caller's DPS function; best weapon returned

Assumptions, stated in results:
  * CLASS_TAGS was written by hand; the game's item files (mod_rules.json
    item_type_tags) give the same rollable affixes for every class;
  * item level 82 crafting (mod level <= 82), for a level 80 character unless
    the caller gives a level; a lower level limits the base and the affixes
    (level_limits.affix_level_cap);
  * 20% quality (+20% local physical damage on martial weapons);
  * implicits only count when they add local damage; unique-only
    (Runemastered / Runeforged) bases are skipped;
  * at most one "+level of skill gems" affix per weapon. The export has no
    mod-family field, so whether two of them (e.g. +all spell and +cold
    spell) can share an item cannot be read from the data; one is the
    conservative choice.
"""

from __future__ import annotations

import itertools
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..data.shared_json import load_shared_json
from .level_limits import affix_level_cap
from .v2_damage_model import DAMAGE_TYPES, Mod
from .v2_skill_db import WeaponStats
from .v2_stat_translate import stat_id_mods

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parent.parent.parent
_BASES_PATH = _REPO / "data" / "game" / "base_items" / "base_items.json"
_MODS_PATH = _REPO / "data" / "game" / "mods" / "mods.json"
_SPAWN_PATH = _REPO / "data" / "game" / "mods" / "spawn_tags.json"

MAX_MOD_LEVEL = 82
MAX_BASE_DROP_LEVEL = 80  # also the character level assumed unless the caller gives one
QUALITY = 20

CLASS_TAGS: Dict[str, Tuple[str, ...]] = {
    "One Hand Mace": ("mace", "one_hand_weapon", "weapon", "default"),
    "Two Hand Mace": ("mace", "two_hand_weapon", "weapon", "default"),
    "One Hand Sword": ("sword", "one_hand_weapon", "weapon", "default"),
    "Two Hand Sword": ("sword", "two_hand_weapon", "weapon", "default"),
    "One Hand Axe": ("axe", "one_hand_weapon", "weapon", "default"),
    "Two Hand Axe": ("axe", "two_hand_weapon", "weapon", "default"),
    "Warstaff": ("warstaff", "two_hand_weapon", "weapon", "default"),
    "Spear": ("spear", "one_hand_weapon", "weapon", "default"),
    "Dagger": ("dagger", "one_hand_weapon", "weapon", "default"),
    "Claw": ("claw", "one_hand_weapon", "weapon", "default"),
    "Flail": ("flail", "one_hand_weapon", "weapon", "default"),
    "Talisman": ("talisman", "two_hand_weapon", "weapon", "default"),
    "Bow": ("bow", "ranged", "two_hand_weapon", "weapon", "default"),
    "Crossbow": ("crossbow", "ranged", "two_hand_weapon", "weapon", "default"),
    "Staff": ("staff", "default"),
    "Wand": ("wand", "default"),
}
CASTER_CLASSES = ("Staff", "Wand")

# Bases whose tooltip shows e.g. "50% of base damage is Lightning"
_BASE_ELEMENT_RE = re.compile(r"^local_weapon_implicit_hidden_%_base_damage_is_(\w+)$")
_LOCAL_ADDED_RE = re.compile(r"^local_(minimum|maximum)_added_(\w+)_damage$")
_SKIP_BASE_RE = re.compile(r"^(Runemastered|Runeforged) ")

_DATA: Optional[Dict[str, Any]] = None


def _load() -> Dict[str, Any]:
    global _DATA
    if _DATA is not None:
        return _DATA
    with open(_BASES_PATH, "r", encoding="utf-8") as f:
        bases = json.load(f).get("base_items") or []
    mods = load_shared_json(_MODS_PATH).get("mods") or []
    with open(_SPAWN_PATH, "r", encoding="utf-8") as f:
        spawn = json.load(f).get("spawn_weights") or {}
    _DATA = {
        "bases": bases,
        "mods": {m["mod_id"]: m for m in mods},
        "spawn": spawn,
    }
    return _DATA


def can_roll(mod_id: str, tags: Sequence[str]) -> bool:
    """PoE spawn rule: walk the mod's weight list; the first tag the item has decides."""
    weights = _load()["spawn"].get(mod_id) or []
    tagset = set(tags)
    for entry in weights:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        if entry[0] in tagset:
            return bool(entry[1])
    return False


def _mid(stat: Dict[str, Any]) -> float:
    return (float(stat.get("min_value", 0)) + float(stat.get("max_value", 0))) / 2.0


@dataclass
class Affix:
    mod_id: str
    gen: str  # PREFIX | SUFFIX
    group: Any
    level: int
    stats: Dict[str, float]  # stat id -> midpoint roll

    def label(self) -> str:
        parts = []
        for sid, v in self.stats.items():
            parts.append(f"{sid} {v:g}")
        return f"{self.mod_id} ({', '.join(parts)})"


def rollable_affixes(item_class: str, max_mod_level: int = MAX_MOD_LEVEL) -> List[Affix]:
    """Best tier per mod group that this class can roll, at or below the cap."""
    tags = CLASS_TAGS.get(item_class)
    if not tags:
        return []
    best: Dict[Tuple[str, Any], Affix] = {}
    for mid, m in _load()["mods"].items():
        if m.get("domain") != 1 or m.get("generation_type_name") not in ("PREFIX", "SUFFIX"):
            continue
        lvl = int(m.get("level_requirement") or 0)
        if lvl > max_mod_level or not can_roll(mid, tags):
            continue
        stats = {
            s["stat_id"]: _mid(s)
            for s in m.get("stats") or []
            if s.get("stat_id") and not s.get("is_empty")
        }
        if not stats:
            continue
        key = (m["generation_type_name"], m.get("type_key"))
        cur = best.get(key)
        if cur is None or lvl > cur.level:
            best[key] = Affix(mid, m["generation_type_name"], m.get("type_key"), lvl, stats)
    return list(best.values())


def weapon_bases(
    item_class: str, top: int = 4, character_level: int = MAX_BASE_DROP_LEVEL
) -> List[Dict[str, Any]]:
    """Strongest craftable bases of a class (unique-only bases skipped)."""
    out = []
    for b in _load()["bases"]:
        if b.get("item_class") != item_class or b.get("unmodifiable"):
            continue
        # drop_level equals the level the base needs (all 413 weapon bases)
        if (b.get("drop_level") or 0) > min(character_level, MAX_BASE_DROP_LEVEL):
            continue
        if _SKIP_BASE_RE.match(b.get("name") or ""):
            continue
        if any("Verisium" in i or "Unique" in i for i in b.get("implicit_mods") or []):
            continue
        out.append(b)
    if item_class in CASTER_CLASSES:
        out.sort(key=lambda b: -(b.get("drop_level") or 0))
        return out[:1]

    def score(b: Dict[str, Any]) -> float:
        w = b.get("weapon") or {}
        avg = (w.get("damage_min", 0) + w.get("damage_max", 0)) / 2.0
        return (
            avg
            * 1000.0
            / max(w.get("attack_time_ms", 1000), 1)
            * (1 + w.get("crit_chance", 5) / 50)
        )

    out = [b for b in out if b.get("weapon")]
    out.sort(key=score, reverse=True)
    # keep the top few plus the best-crit base (crit bases win with crit supports)
    picks = out[:top]
    by_crit = sorted(out, key=lambda b: -(b["weapon"].get("crit_chance", 0)))[:1]
    for b in by_crit:
        if b not in picks:
            picks.append(b)
    return picks


def _implicit_stats(base: Dict[str, Any]) -> Dict[str, float]:
    mods = _load()["mods"]
    vals: Dict[str, float] = {}
    for mid in base.get("implicit_mods") or []:
        m = mods.get(mid)
        if not m:
            continue
        for s in m.get("stats") or []:
            if s.get("stat_id") and not s.get("is_empty"):
                vals[s["stat_id"]] = vals.get(s["stat_id"], 0.0) + _mid(s)
    return vals


def build_weapon(base: Dict[str, Any], affixes: Sequence[Affix]) -> WeaponStats:
    """Apply local mods to a base; collect the global ones."""
    w = base.get("weapon") or {}
    item_class = base.get("item_class") or ""
    stats: Dict[str, float] = {}
    implicits = _implicit_stats(base)
    for sid, v in implicits.items():
        if _LOCAL_ADDED_RE.match(sid):  # implicits: only local added damage counts
            stats[sid] = stats.get(sid, 0.0) + v
    for a in affixes:
        for sid, v in a.stats.items():
            stats[sid] = stats.get(sid, 0.0) + v

    caster = item_class in CASTER_CLASSES
    dmg: Dict[str, List[float]] = {}
    if not caster:
        dmg["physical"] = [float(w.get("damage_min", 0)), float(w.get("damage_max", 0))]
        for sid, share in implicits.items():  # part of the base damage is another type
            m = _BASE_ELEMENT_RE.match(sid)
            if m and m.group(1) in DAMAGE_TYPES:
                full = [float(w.get("damage_min", 0)), float(w.get("damage_max", 0))]
                dmg[m.group(1)] = [x * share / 100.0 for x in full]
                dmg["physical"] = [x - y for x, y in zip(dmg["physical"], dmg[m.group(1)])]
    global_vals: Dict[str, float] = {}
    for sid, v in stats.items():
        m = _LOCAL_ADDED_RE.match(sid)
        if m and m.group(2) in DAMAGE_TYPES and not caster:
            pair = dmg.setdefault(m.group(2), [0.0, 0.0])
            pair[0 if m.group(1) == "minimum" else 1] += v
        elif not sid.startswith("local_"):
            global_vals[sid] = global_vals.get(sid, 0.0) + v

    if "physical" in dmg:
        # Game text (keyword Quality): "Martial Weapons gain 1% more Physical damage per Quality"
        inc = stats.get("local_physical_damage_+%", 0.0)
        scale = (1 + inc / 100.0) * (1 + QUALITY / 100.0)
        dmg["physical"] = [x * scale for x in dmg["physical"]]

    attack_time = float(w.get("attack_time_ms", 1000)) / 1000.0
    attack_time /= 1 + stats.get("local_attack_speed_+%", 0.0) / 100.0
    crit = float(w.get("crit_chance", 0.0)) * (
        1 + stats.get("local_critical_strike_chance_+%", 0.0) / 100.0
    )
    gmods, _unmapped = stat_id_mods(global_vals, source=base.get("name", ""), vs_unique=True)
    return WeaponStats(
        item_class=item_class,
        base_name=base.get("name") or "",
        damage={t: (a, b) for t, (a, b) in dmg.items() if b > 0},
        attack_time=attack_time,
        crit_chance=crit,
        crit_bonus_base=stats.get("local_critical_strike_multiplier_+", 0.0),
        global_mods=[m for m in gmods if m.stat != "GemLevel"],
        gem_levels=[m for m in gmods if m.stat == "GemLevel"],
        affixes=[a.label() for a in affixes],
    )


def weapon_mods(weapon: WeaponStats) -> List[Mod]:
    """Mods the weapon contributes to the shared pool (local crit bonus included)."""
    out = list(weapon.global_mods)
    if weapon.crit_bonus_base:
        out.append(
            Mod(
                "CritMultiplier",
                "BASE",
                weapon.crit_bonus_base,
                frozenset({"Attack"}),
                source=weapon.base_name,
            )
        )
    return out


_USEFUL_LOCAL = re.compile(
    r"^local_(physical_damage_\+%|attack_speed_\+%|critical_strike_chance_\+%|"
    r"critical_strike_multiplier_\+|(minimum|maximum)_added_\w+_damage)$"
)


def _useful(affix: Affix, caster: bool) -> bool:
    for sid in affix.stats:
        if not caster and _USEFUL_LOCAL.match(sid):
            return True
        if not sid.startswith("local_"):
            mods, _ = stat_id_mods({sid: 1.0})
            if mods:
                return True
    return False


def _gem_level_affix(affix: Affix) -> bool:
    return any("skill_gem_level_+" in sid for sid in affix.stats)


@dataclass
class CraftResult:
    weapon: WeaponStats
    score: float
    combos_tried: int


def best_weapon(
    item_class: str,
    score_fn: Callable[[WeaponStats], float],
    max_mod_level: int = MAX_MOD_LEVEL,
    top_bases: int = 4,
    prefix_pool: int = 9,
    suffix_pool: int = 7,
    character_level: int = MAX_BASE_DROP_LEVEL,
) -> Optional[CraftResult]:
    """Search 3+3 affix sets on the best bases and keep the highest score."""
    caster = item_class in CASTER_CLASSES
    max_mod_level = affix_level_cap(character_level, max_mod_level)
    affixes = [a for a in rollable_affixes(item_class, max_mod_level) if _useful(a, caster)]
    bases = weapon_bases(item_class, top_bases, character_level)
    if not bases:
        return None

    # Pre-rank single affixes on the first base to keep the search small.
    def solo(a: Affix) -> float:
        return score_fn(build_weapon(bases[0], [a]))

    def pool(gen: str, size: int) -> List[Affix]:
        ranked = sorted((a for a in affixes if a.gen == gen), key=solo, reverse=True)
        out: List[Affix] = []
        levels = 0
        for a in ranked:
            if _gem_level_affix(a):
                if levels >= 2:  # only one can be used; keep a spare
                    continue
                levels += 1
            out.append(a)
            if len(out) >= size:
                break
        return out

    pre = pool("PREFIX", prefix_pool)
    suf = pool("SUFFIX", suffix_pool)

    best: Optional[CraftResult] = None
    tried = 0
    for base in bases:
        for p in itertools.combinations(pre, min(3, len(pre))):
            for s in itertools.combinations(suf, min(3, len(suf))):
                if sum(1 for a in p + s if _gem_level_affix(a)) > 1:
                    continue
                wpn = build_weapon(base, p + s)
                sc = score_fn(wpn)
                tried += 1
                if best is None or sc > best.score:
                    best = CraftResult(wpn, sc, 0)
    if best:
        best.combos_tried = tried
    return best


__all__ = [
    "CASTER_CLASSES",
    "CLASS_TAGS",
    "MAX_MOD_LEVEL",
    "Affix",
    "CraftResult",
    "best_weapon",
    "build_weapon",
    "can_roll",
    "rollable_affixes",
    "weapon_bases",
    "weapon_mods",
]
