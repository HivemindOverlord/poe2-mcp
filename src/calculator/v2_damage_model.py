"""
Hit-DPS model for 1.0 data: one modifier pool, spells and attacks alike.

Every damage source (skill gem stats, supports, weapon, ascendancy nodes,
the passive-tree allowance) is reduced to a flat list of ``Mod`` records,
and ``compute_hit_dps`` turns a ``SkillBase`` plus that list into DPS.

Data flow:
    SkillBase (per-type base damage, use time, base crit, keywords)
      -> flat added damage x effectiveness
      -> skill conversion, then "gain as extra" (both before modifiers,
         so converted/gained damage scales only with its FINAL type)
      -> per type: x (1 + sum increased) x product(more)
      -> expected crit multiplier
      -> x uses per second, x (1 - enemy resistance)

Scope (stated, not hidden): single target, every hit lands (accuracy is
not modelled), no damage over time / ailments, no projectile counts,
chains, repeats or overlaps. Conditional mods are filtered out before
they reach this module (see v2_stat_translate).

Lightweight: no MCP, SQLAlchemy or game-data imports, so tests are cheap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

DAMAGE_TYPES: Tuple[str, ...] = ("physical", "fire", "cold", "lightning", "chaos")
ELEMENTAL: FrozenSet[str] = frozenset({"fire", "cold", "lightning"})

# PoE2 base critical damage bonus: crits deal +100% (200% total).
BASE_CRIT_BONUS = 100.0


@dataclass(frozen=True)
class Mod:
    """One modifier.

    stat:   Damage | Speed | CritChance | CritMultiplier | CritChanceBase |
            CritOverride | GainAs | Added | CannotCrit | DealNo | PhysLucky |
            GemLevel
    kind:   INC | MORE | BASE | FLAG
    keywords: every keyword must be on the skill for the mod to apply
            (Spell, Attack, Hit, Melee, Projectile, Area, Cast, ...).
    damage_type: for Damage/GainAs/Added/DealNo: a DAMAGE_TYPES entry,
            "elemental", "random" (GainAs only) or None (= all damage).
    value2: max end of an Added range (value is the min end).
    """

    stat: str
    kind: str
    value: float
    keywords: FrozenSet[str] = frozenset()
    damage_type: Optional[str] = None
    value2: float = 0.0
    source: str = ""


@dataclass
class SkillBase:
    """What the skill itself brings, before any modifier."""

    name: str
    kind: str  # "spell" | "attack"
    keywords: FrozenSet[str]
    base_damage: Dict[str, Tuple[float, float]]  # type -> (min, max)
    use_time: float  # seconds per use before speed modifiers
    base_crit: float  # percent
    added_effectiveness: float = 1.0  # multiplier for flat added damage
    conversion: Dict[str, Dict[str, float]] = field(default_factory=dict)  # src -> {dst: %}
    skill_types: FrozenSet[str] = frozenset()
    gem_level: int = 1
    notes: List[str] = field(default_factory=list)


@dataclass
class DpsResult:
    dps: float
    average_hit: float
    uses_per_second: float
    crit_chance: float  # percent
    crit_bonus: float  # percent bonus on crit (100 = double damage)
    per_type_hit: Dict[str, float]
    breakdown: Dict[str, object] = field(default_factory=dict)


def _applies(mod: Mod, keywords: FrozenSet[str]) -> bool:
    return mod.keywords <= keywords


def _type_matches(mod_type: Optional[str], dtype: str) -> bool:
    if mod_type is None:
        return True
    if mod_type == "elemental":
        return dtype in ELEMENTAL
    return mod_type == dtype


def _sum(mods: Iterable[Mod], stat: str, kind: str) -> float:
    return sum(m.value for m in mods if m.stat == stat and m.kind == kind)


def _product(mods: Iterable[Mod], stat: str) -> float:
    out = 1.0
    for m in mods:
        if m.stat == stat and m.kind == "MORE":
            out *= 1.0 + m.value / 100.0
    return out


def compute_hit_dps(
    skill: SkillBase,
    mods: List[Mod],
    enemy_resistance: Optional[Dict[str, float]] = None,
) -> DpsResult:
    """Expected hit DPS against one target."""
    res = enemy_resistance or {}
    active = [m for m in mods if _applies(m, skill.keywords)]

    # 1) base + flat added (added scales with the skill's effectiveness)
    lo = {t: 0.0 for t in DAMAGE_TYPES}
    hi = {t: 0.0 for t in DAMAGE_TYPES}
    for t, (a, b) in skill.base_damage.items():
        lo[t] += a
        hi[t] += b
    for m in active:
        if m.stat == "Added" and m.kind == "BASE" and m.damage_type in lo:
            lo[m.damage_type] += m.value * skill.added_effectiveness
            hi[m.damage_type] += m.value2 * skill.added_effectiveness

    # 2) skill conversion (percent of source moved to destination)
    for src, dsts in skill.conversion.items():
        total = min(100.0, sum(dsts.values()))
        if total <= 0 or src not in lo:
            continue
        s_lo, s_hi = lo[src], hi[src]
        for dst, pct in dsts.items():
            share = pct / 100.0 * (100.0 / max(total, 100.0))
            lo[dst] += s_lo * share
            hi[dst] += s_hi * share
        lo[src] = s_lo * (1 - total / 100.0)
        hi[src] = s_hi * (1 - total / 100.0)

    # 3) gain-as-extra, computed from the post-conversion pool
    pool_lo, pool_hi = sum(lo.values()), sum(hi.values())
    for m in active:
        if m.stat != "GainAs" or m.kind != "BASE":
            continue
        targets = sorted(ELEMENTAL) if m.damage_type == "random" else [m.damage_type]
        share = m.value / 100.0 / len(targets)
        for t in targets:
            if t in lo:
                lo[t] += pool_lo * share
                hi[t] += pool_hi * share

    # "deal no X damage" flags
    for m in active:
        if m.stat == "DealNo" and m.kind == "FLAG":
            for t in DAMAGE_TYPES:
                if _type_matches(m.damage_type, t):
                    lo[t] = hi[t] = 0.0

    lucky_phys = any(m.stat == "PhysLucky" and m.kind == "FLAG" for m in active)

    # 4) increased / more per final damage type
    per_type: Dict[str, float] = {}
    inc_by_type: Dict[str, float] = {}
    more_by_type: Dict[str, float] = {}
    for t in DAMAGE_TYPES:
        if hi[t] <= 0:
            continue
        typed = [m for m in active if m.stat == "Damage" and _type_matches(m.damage_type, t)]
        inc = _sum(typed, "Damage", "INC")
        more = _product(typed, "Damage")
        if t == "physical" and lucky_phys:
            avg = lo[t] + (hi[t] - lo[t]) * 2.0 / 3.0  # E[max of two uniform rolls]
        else:
            avg = (lo[t] + hi[t]) / 2.0
        per_type[t] = max(0.0, avg * (1.0 + inc / 100.0) * more)
        inc_by_type[t] = inc
        more_by_type[t] = more
    hit = sum(per_type.values())

    # 5) crit
    cannot_crit = any(m.stat == "CannotCrit" for m in active)
    overrides = [m.value for m in active if m.stat == "CritOverride"]
    base_crit = max(overrides) if overrides else skill.base_crit
    base_crit += _sum(active, "CritChanceBase", "BASE")
    crit = (
        base_crit
        * (1.0 + _sum(active, "CritChance", "INC") / 100.0)
        * _product(active, "CritChance")
    )
    crit = 0.0 if cannot_crit else max(0.0, min(100.0, crit))
    bonus = (
        (BASE_CRIT_BONUS + _sum(active, "CritMultiplier", "BASE"))
        * (1.0 + _sum(active, "CritMultiplier", "INC") / 100.0)
        * _product(active, "CritMultiplier")
    )
    crit_factor = 1.0 + crit / 100.0 * bonus / 100.0

    # 6) speed
    inc_speed = _sum(active, "Speed", "INC")
    more_speed = _product(active, "Speed")
    uses = (1.0 / max(skill.use_time, 1e-6)) * (1.0 + inc_speed / 100.0) * more_speed

    # 7) resistances (penetration not modelled)
    mitigated = {t: v * (1.0 - res.get(t, 0.0) / 100.0) for t, v in per_type.items()}
    avg_hit = sum(mitigated.values()) * crit_factor
    dps = avg_hit * uses

    return DpsResult(
        dps=dps,
        average_hit=avg_hit,
        uses_per_second=uses,
        crit_chance=crit,
        crit_bonus=bonus,
        per_type_hit={t: v * crit_factor for t, v in mitigated.items()},
        breakdown={
            "base_after_conversion": {
                t: (round(lo[t], 1), round(hi[t], 1)) for t in DAMAGE_TYPES if hi[t] > 0
            },
            "increased_by_type": inc_by_type,
            "more_by_type": {t: round(v, 4) for t, v in more_by_type.items()},
            "increased_speed": inc_speed,
            "more_speed": round(more_speed, 4),
            "crit_chance": round(crit, 2),
            "crit_bonus": round(bonus, 1),
            "cannot_crit": cannot_crit,
            "hit_before_crit": round(hit, 1),
        },
    )


def gem_level_bonus(mods: List[Mod], skill_keywords: FrozenSet[str], skill_types) -> int:
    """Sum +gem-level mods that apply to this skill.

    GemLevel mods use keywords for the skill family (Spell, Melee,
    Projectile) and damage_type for element-specific spell levels
    ("fire" -> needs the Fire skill type). damage_type "attr:str" etc.
    marks Gemling-style per-attribute levels; callers pass those keywords.
    """
    total = 0
    st = set(skill_types or ())
    for m in mods:
        if m.stat != "GemLevel" or not _applies(m, skill_keywords):
            continue
        if m.damage_type and m.damage_type.capitalize() not in st:
            continue
        total += int(m.value)
    return total
