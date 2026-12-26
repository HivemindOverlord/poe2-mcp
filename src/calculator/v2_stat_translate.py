"""
Turn 1.0 game data into v2_damage_model.Mod records.

Two sources of stats:
  * statSets in skill_gems_v2.json (active skills and supports) carry a
    PoB-style ``statMap``: stat id -> mod(name, type, flag1, flag2, tags).
    ``statset_mods`` reads the values (constantStats + per-level stats)
    and maps them through ``_from_statmap_mod``.
  * Gear affixes and passive/ascendancy nodes give bare stat ids and
    values; ``stat_id_mods`` maps a curated table of damage stats.

Conditional mods (enemy frozen, low life, rage, distance, per-stat,
charges consumed, ...) are NOT applied. They are returned as skipped
notes so callers can say what was left out. The only conditions treated
as met are those that hold against a single boss: the target is a unique
(or rare-or-unique) enemy, and buffs the support itself grants with no
further condition.

Also here: ``rpn_matches`` for support require/exclude skill-type rules.
"""

from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

from .v2_damage_model import DAMAGE_TYPES, Mod

# statMap mod names -> (stat, damage_type)
_NAME_MAP: Dict[str, Tuple[str, Optional[str]]] = {
    "Damage": ("Damage", None),
    "PhysicalDamage": ("Damage", "physical"),
    "FireDamage": ("Damage", "fire"),
    "ColdDamage": ("Damage", "cold"),
    "LightningDamage": ("Damage", "lightning"),
    "ChaosDamage": ("Damage", "chaos"),
    "ElementalDamage": ("Damage", "elemental"),
    "Speed": ("Speed", None),
    "CritChance": ("CritChance", None),
    "CritMultiplier": ("CritMultiplier", None),
    "DamageGainAsPhysical": ("GainAs", "physical"),
    "DamageGainAsFire": ("GainAs", "fire"),
    "DamageGainAsCold": ("GainAs", "cold"),
    "DamageGainAsLightning": ("GainAs", "lightning"),
    "DamageGainAsChaos": ("GainAs", "chaos"),
}
_ADDED_RE = re.compile(r"^(Physical|Fire|Cold|Lightning|Chaos)(Min|Max)$")

# PoB flag names that are keywords a skill can carry. Anything else
# (Dot, Ailment, Ignite, Poison, Bleed, Thorns, Warcry, ...) also becomes
# a required keyword, which hit skills never have, so the mod drops out.
_FLAG_ALIASES = {"Spell": "Spell", "Attack": "Attack", "Cast": "Cast", "Hit": "Hit"}

# Bare stat ids (gear, passives, ascendancies, unmapped support stats).
# value spec: (stat, kind, keywords, damage_type)
_STAT_TABLE: Dict[str, Tuple[str, str, FrozenSet[str], Optional[str]]] = {
    "damage_+%": ("Damage", "INC", frozenset(), None),
    "spell_damage_+%": ("Damage", "INC", frozenset({"Spell"}), None),
    "attack_damage_+%": ("Damage", "INC", frozenset({"Attack"}), None),
    "melee_damage_+%": ("Damage", "INC", frozenset({"Melee"}), None),
    "projectile_damage_+%": ("Damage", "INC", frozenset({"Projectile"}), None),
    "area_damage_+%": ("Damage", "INC", frozenset({"Area"}), None),
    "elemental_damage_+%": ("Damage", "INC", frozenset(), "elemental"),
    "physical_damage_+%": ("Damage", "INC", frozenset(), "physical"),
    "fire_damage_+%": ("Damage", "INC", frozenset(), "fire"),
    "cold_damage_+%": ("Damage", "INC", frozenset(), "cold"),
    "lightning_damage_+%": ("Damage", "INC", frozenset(), "lightning"),
    "chaos_damage_+%": ("Damage", "INC", frozenset(), "chaos"),
    "elemental_damage_with_attack_skills_+%": (
        "Damage",
        "INC",
        frozenset({"Attack"}),
        "elemental",
    ),
    "staff_mod_all_spell_damage_+%_final": ("Damage", "MORE", frozenset({"Spell"}), None),
    "wand_mod_all_spell_damage_+%_final": ("Damage", "MORE", frozenset({"Spell"}), None),
    "attack_speed_+%": ("Speed", "INC", frozenset({"Attack"}), None),
    # An attack skill's own "% more attack speed" (Charged Slash, Earthrend)
    "supplementary_stat_container_attack_speed_+%_final": (
        "Speed",
        "MORE",
        frozenset({"Attack"}),
        None,
    ),
    "base_cast_speed_+%": ("Speed", "INC", frozenset({"Cast"}), None),
    "skill_speed_+%": ("Speed", "INC", frozenset(), None),
    "critical_strike_chance_+%": ("CritChance", "INC", frozenset(), None),
    "spell_critical_strike_chance_+%": ("CritChance", "INC", frozenset({"Spell"}), None),
    "attack_critical_strike_chance_+%": ("CritChance", "INC", frozenset({"Attack"}), None),
    # Shown as "% increased Critical Damage Bonus": scales the bonus, does not add to it
    "base_critical_strike_multiplier_+": ("CritMultiplier", "INC", frozenset(), None),
    "base_spell_critical_strike_multiplier_+": (
        "CritMultiplier",
        "INC",
        frozenset({"Spell"}),
        None,
    ),
    "non_skill_base_all_damage_%_to_gain_as_physical": ("GainAs", "BASE", frozenset(), "physical"),
    "non_skill_base_all_damage_%_to_gain_as_fire": ("GainAs", "BASE", frozenset(), "fire"),
    "non_skill_base_all_damage_%_to_gain_as_cold": ("GainAs", "BASE", frozenset(), "cold"),
    "non_skill_base_all_damage_%_to_gain_as_lightning": (
        "GainAs",
        "BASE",
        frozenset(),
        "lightning",
    ),
    "non_skill_base_all_damage_%_to_gain_as_chaos": ("GainAs", "BASE", frozenset(), "chaos"),
    "non_skill_base_all_damage_%_to_gain_as_random_element": (
        "GainAs",
        "BASE",
        frozenset(),
        "random",
    ),
    "global_cannot_crit": ("CannotCrit", "FLAG", frozenset(), None),
    "deal_no_elemental_damage": ("DealNo", "FLAG", frozenset(), "elemental"),
    "base_deal_no_chaos_damage": ("DealNo", "FLAG", frozenset(), "chaos"),
    "physical_damage_is_lucky": ("PhysLucky", "FLAG", frozenset(), None),
    # Blood Mage: spells have a fixed 15% base crit chance (permyriad)
    "base_spell_critical_strike_chance_override_permyriad": (
        "CritOverride",
        "BASE",
        frozenset({"Spell"}),
        None,
    ),
    # Unmapped support stats seen in 1.0 (Brutality, Mobility penalties)
    "support_steel_infusion_elemental_damage_+%_final": (
        "Damage",
        "MORE",
        frozenset(),
        "elemental",
    ),
    "support_mobility_damage_+%_final": ("Damage", "MORE", frozenset(), None),
    # +levels
    "spell_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Spell"}), None),
    "fire_spell_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Spell"}), "fire"),
    "cold_spell_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Spell"}), "cold"),
    "lightning_spell_skill_gem_level_+": (
        "GemLevel",
        "BASE",
        frozenset({"Spell"}),
        "lightning",
    ),
    "chaos_spell_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Spell"}), "chaos"),
    "physical_spell_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Spell"}), "physical"),
    "melee_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Melee"}), None),
    "projectile_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"Projectile"}), None),
    "strength_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"AttrStr"}), None),
    "dexterity_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"AttrDex"}), None),
    "intelligence_skill_gem_level_+": ("GemLevel", "BASE", frozenset({"AttrInt"}), None),
}

# Stats that only hold against a single unique target ("boss" mode).
_BOSS_STAT_TABLE: Dict[str, Tuple[str, str, FrozenSet[str], Optional[str]]] = {
    "hit_damage_+%_vs_unique_enemies": ("Damage", "INC", frozenset({"Hit"}), None),
    "critical_strike_multiplier_+_vs_unique_enemies": (
        "CritMultiplier",
        "INC",
        frozenset(),
        None,
    ),
    "ascendancy_assassin_damage_vs_rare_and_unique_enemies_+%_final": (
        "Damage",
        "MORE",
        frozenset(),
        None,
    ),
    "knight_damage_+%_final_when_exactly_one_rare_or_unique": (
        "Damage",
        "MORE",
        frozenset(),
        None,
    ),
}

_DIVISORS = {"base_spell_critical_strike_chance_override_permyriad": 100.0}


def stat_id_mods(
    stat_values: Dict[str, Any], source: str = "", vs_unique: bool = True
) -> Tuple[List[Mod], List[str]]:
    """Map bare stat ids to Mods. Returns (mods, unmapped damage-ish stat ids)."""
    mods: List[Mod] = []
    unmapped: List[str] = []
    for sid, val in (stat_values or {}).items():
        spec = _STAT_TABLE.get(sid) or (_BOSS_STAT_TABLE.get(sid) if vs_unique else None)
        if spec is None:
            if _looks_damage_related(sid):
                unmapped.append(sid)
            continue
        try:
            v = float(val) / _DIVISORS.get(sid, 1.0)
        except (TypeError, ValueError):
            continue
        stat, kind, kws, dtype = spec
        mods.append(Mod(stat, kind, v, kws, dtype, source=source or sid))
    return mods, unmapped


def _looks_damage_related(sid: str) -> bool:
    return any(k in sid for k in ("damage", "critical", "speed", "gain_as", "gem_level"))


# ---------------------------------------------------------------- RPN rules


def rpn_matches(tokens: Iterable[str], skill_types: Set[str]) -> bool:
    """Evaluate a require/exclude skill-type rule against a skill's types.

    Tokens are reverse-Polish (AND / OR / NOT operators); whatever is left
    on the stack is OR-ed together, which is how bare lists like
    ['Hit', 'DamageOverTime'] mean "either". Empty rule -> True.
    """
    stack: List[bool] = []
    toks = list(tokens or [])
    if not toks:
        return True
    for t in toks:
        if t == "AND" and len(stack) >= 2:
            b, a = stack.pop(), stack.pop()
            stack.append(a and b)
        elif t == "OR" and len(stack) >= 2:
            b, a = stack.pop(), stack.pop()
            stack.append(a or b)
        elif t == "NOT" and stack:
            stack.append(not stack.pop())
        else:
            stack.append(t in skill_types)
    return any(stack)


# ---------------------------------------------------------------- statMaps


def _as_tag_list(tags: Any) -> List[Dict[str, Any]]:
    if not tags:
        return []
    if isinstance(tags, dict):
        if "type" in tags:
            return [tags]
        return [v for v in tags.values() if isinstance(v, dict)]
    if isinstance(tags, list):
        return [t for t in tags if isinstance(t, dict)]
    return []


def _condition_ok(tags: List[Dict[str, Any]], skill_types: Set[str], vs_unique: bool) -> bool:
    """True when every tag holds for a single-boss, always-on scenario."""
    for t in tags:
        ttype = t.get("type")
        if ttype == "GlobalEffect":
            continue  # buff the support grants itself
        if ttype == "SkillType":
            names = t.get("skillTypeList") or [t.get("skillType")]
            hit = any(n in skill_types for n in names if n)
            if bool(t.get("neg")) == hit:
                return False
            continue
        if ttype == "ActorCondition" and vs_unique:
            var = t.get("var") or ""
            if var in ("Unique", "RareOrUnique") and not t.get("neg"):
                continue
        return False
    return True


def _from_statmap_mod(
    mod: Dict[str, Any],
    value: float,
    skill_types: Set[str],
    vs_unique: bool,
    source: str,
) -> Tuple[Optional[Mod], Optional[str]]:
    """One statMap mod dict -> (Mod or None, skip reason or None)."""
    if not isinstance(mod, dict) or not mod.get("__mod"):
        return None, None
    name = mod.get("name") or ""
    kind = mod.get("type") or ""
    tags = _as_tag_list(mod.get("tags"))
    if not _condition_ok(tags, skill_types, vs_unique):
        return None, f"{source}: conditional ({name})"
    kws: Set[str] = set()
    for f in (mod.get("flag1"), mod.get("flag2")):
        if isinstance(f, str) and f:
            kws.add(_FLAG_ALIASES.get(f, f))
    if isinstance(mod.get("value"), (int, float)):
        value = float(mod["value"])
    m = _ADDED_RE.match(name)
    if m and kind == "BASE":
        dtype = m.group(1).lower()
        # Min and Max arrive as separate mods; the caller pairs them.
        return (
            Mod(
                "AddedMin" if m.group(2) == "Min" else "AddedMax",
                "BASE",
                value,
                frozenset(kws),
                dtype,
                source=source,
            ),
            None,
        )
    mapped = _NAME_MAP.get(name)
    if mapped is None or kind not in ("INC", "MORE", "BASE"):
        return None, None
    stat, dtype = mapped
    return Mod(stat, kind, value, frozenset(kws), dtype, source=source), None


def _pair_added(mods: List[Mod]) -> List[Mod]:
    """Merge AddedMin/AddedMax halves into Added(min, max) mods."""
    out: List[Mod] = []
    mins: Dict[Tuple, float] = {}
    maxs: Dict[Tuple, float] = {}
    for m in mods:
        key = (m.damage_type, m.keywords, m.source)
        if m.stat == "AddedMin":
            mins[key] = mins.get(key, 0.0) + m.value
        elif m.stat == "AddedMax":
            maxs[key] = maxs.get(key, 0.0) + m.value
        else:
            out.append(m)
    for key in set(mins) | set(maxs):
        dtype, kws, src = key
        out.append(Mod("Added", "BASE", mins.get(key, 0.0), kws, dtype, maxs.get(key, 0.0), src))
    return out


def statset_values(statset: Dict[str, Any], level_index: int) -> Dict[str, float]:
    """Stat id -> value for one statSet at a level (constantStats + stats)."""
    vals: Dict[str, float] = {}
    for pair in statset.get("constantStats") or []:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            try:
                vals[pair[0]] = vals.get(pair[0], 0.0) + float(pair[1])
            except (TypeError, ValueError):
                pass
    stats = statset.get("stats")
    levels = statset.get("levels") or []
    entry: Dict[str, Any] = {}
    if isinstance(levels, list) and levels:
        entry = levels[max(0, min(level_index, len(levels) - 1))] or {}
    if isinstance(stats, list):
        for i, sid in enumerate(stats):
            raw = entry.get(str(i + 1)) if isinstance(entry, dict) else None
            if raw is None:
                vals.setdefault(sid, 1.0)  # flag stat (no value column)
            else:
                try:
                    vals[sid] = float(raw)
                except (TypeError, ValueError):
                    vals.setdefault(sid, 1.0)
    return vals


def statset_mods(
    statset: Dict[str, Any],
    level_index: int,
    skill_types: Set[str],
    vs_unique: bool = True,
    source: str = "",
    ignore: Iterable[str] = (),
) -> Tuple[List[Mod], List[str]]:
    """All unconditional damage Mods a statSet grants, plus skip notes."""
    vals = statset_values(statset, level_index)
    smap = statset.get("statMap") or {}
    mods: List[Mod] = []
    skipped: List[str] = []
    ignore_set = set(ignore)
    for sid, val in vals.items():
        if sid in ignore_set:
            continue
        entry = smap.get(sid)
        if entry is None:
            extra, _ = stat_id_mods({sid: val}, source=source, vs_unique=vs_unique)
            mods.extend(extra)
            continue
        scale = 1.0
        parts: List[Any]
        if isinstance(entry, list):
            parts = entry
        elif isinstance(entry, dict) and ("__mod" in entry or "__flag" in entry):
            parts = [entry]
        elif isinstance(entry, dict):
            if entry.get("div"):
                scale /= float(entry["div"])
            if entry.get("mult"):
                scale *= float(entry["mult"])
            parts = [entry[k] for k in sorted(entry) if k.isdigit()]
        else:
            continue
        for part in parts:
            m, why = _from_statmap_mod(part, val * scale, skill_types, vs_unique, source)
            if m is not None:
                mods.append(m)
            elif why:
                skipped.append(why)
    return _pair_added(mods), skipped


def skill_keywords(
    skill_types: Iterable[str], base_flags: Optional[Dict[str, Any]] = None
) -> FrozenSet[str]:
    """Keywords a skill satisfies for mod matching."""
    st = set(skill_types or ())
    kws: Set[str] = set()
    for k in ("Spell", "Attack", "Hit", "Melee", "Projectile", "Area"):
        if k in st:
            kws.add(k)
    for k, v in (base_flags or {}).items():
        if v and k in ("attack", "spell", "melee", "projectile", "area", "hit"):
            kws.add(k.capitalize())
    if "Spell" in kws:
        kws.add("Cast")
    if "Attack" in kws:
        kws.add("Hit")  # every attack hits
    return frozenset(kws)


__all__ = [
    "DAMAGE_TYPES",
    "rpn_matches",
    "skill_keywords",
    "stat_id_mods",
    "statset_mods",
    "statset_values",
]
