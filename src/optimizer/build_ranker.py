"""
Rank the highest-DPS skill + supports + weapon + ascendancy combinations.

Uses only the 1.0 game data in data/game (no network):
    v2_skill_db        -> every active spell and attack gem, at a gem level
    weapon_crafter     -> best craftable weapon per allowed weapon class
                          (staff or wand for spells)
    v2_support_optimizer -> best five supports
    ascendancy_damage  -> best eight ascendancy points per ascendancy
    v2_damage_model    -> one shared hit-DPS formula for all of the above

Data flow per skill:
    1. supports with a plain weapon -> craft weapon -> supports again
    2. keep the strongest skills (screen), then for each one try every
       ascendancy, keep the best three, and re-run weapon + supports on
       those with the ascendancy in place
    3. sort by DPS, one row per skill (its best class/ascendancy)

Everything else on the character (passive tree, armour, jewellery,
jewels) is a flat allowance (DEFAULT_ALLOWANCE), the same for every
skill, so the ranking compares skills, supports, weapons and ascendancies
on equal footing. Absolute numbers are a yardstick, not a promise.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ..calculator.ascendancy_damage import ascendancy_classes, best_allocation
from ..calculator.level_limits import affix_level_cap
from ..calculator.v2_damage_model import DpsResult, Mod, compute_hit_dps, gem_level_bonus
from ..calculator.v2_skill_db import (
    DEFAULT_GEM_LEVEL,
    SkillSpec,
    WeaponStats,
    attack_base,
    attr_keywords,
    list_player_hit_skills,
    resolve_skill,
    spell_base,
    why_no_hit,
)
from ..calculator.weapon_crafter import (
    CASTER_CLASSES,
    MAX_MOD_LEVEL,
    best_weapon,
    build_weapon,
    weapon_bases,
    weapon_mods,
)
from .v2_support_optimizer import SupportInfo, optimize_supports

logger = logging.getLogger(__name__)

DEFAULT_LEVEL = 80

DEFAULT_ALLOWANCE: Tuple[Mod, ...] = (
    Mod("Damage", "INC", 100.0, source="tree and gear allowance"),
    Mod("CritChance", "INC", 50.0, source="tree and gear allowance"),
)

# Skill types we do not rank as a sustained single-target hit.
EXCLUDED_TYPES = frozenset(
    {
        "Persistent",
        "Triggered",
        "InbuiltTrigger",
        "Meta",
        "Minion",
        "CreatesMinion",
        "Cooldown",
        "Channel",
        "SkillGrantedBySupport",
        "Totem",
        "Trapped",
        "Mineable",
        "Buff",
        "Aura",
        "Herald",
        "Warcry",
        "Retaliation",
        "HasUsageCondition",
        "DualWieldOnly",
    }
)

# Skills that cannot keep hitting one healthy boss, by effect id. The reason is
# from the gem's own 1.0 description; no stat or skill type marks these.
NOT_SUSTAINED: Dict[str, str] = {
    "LightningWarpPlayer": "only explodes an enemy low enough on life to be Culled, and the "
    "explosion damages the enemies around it",
    "LivingBombPlayer": "one bomb at a time, and it explodes only after enough damage is dealt "
    "to the enemy or it dies",
    "SnapPlayer": "needs a Frozen, Shocked or Ignited enemy and consumes the ailment",
    "WyvernDevourPlayer": "needs a Corpse or an enemy low enough on life to be Culled",
    "DetonateDeadPlayer": "needs a Corpse",
}


def not_ranked_reason(spec: SkillSpec) -> Optional[str]:
    """Why hit x uses per second is not this skill's boss damage, or None."""
    if spec.effect_id in NOT_SUSTAINED:
        return NOT_SUSTAINED[spec.effect_id]
    excluded = sorted(spec.skill_types & EXCLUDED_TYPES)
    if excluded:
        return f"not a plain repeatable hit ({', '.join(excluded)})"
    if spec.fake_hit:
        return "its damage is burning, not hits"
    if spec.kind == "attack" and not spec.weapon_classes:
        return "its weapon type is not modelled (unarmed or shield skill)"
    return None


@dataclass
class BuildResult:
    skill: str
    kind: str
    gem_level: int
    dps: float
    result: DpsResult
    supports: List[str]
    weapon: Optional[WeaponStats]
    ascendancy: Optional[str] = None
    base_class: Optional[str] = None
    ascendancy_nodes: List[str] = field(default_factory=list)
    ascendancy_points: int = 0
    not_counted: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        w = self.weapon
        r = self.result
        return {
            "skill": self.skill,
            "kind": self.kind,
            "gem_level": self.gem_level,
            "dps": round(self.dps, 1),
            "class": self.base_class,
            "ascendancy": self.ascendancy,
            "ascendancy_nodes": self.ascendancy_nodes,
            "ascendancy_points": self.ascendancy_points,
            "supports": self.supports,
            "weapon": (
                {
                    "class": w.item_class,
                    "base": w.base_name,
                    "affixes": w.affixes,
                    "damage": {t: [round(a, 1), round(b, 1)] for t, (a, b) in w.damage.items()},
                    "attack_time": round(w.attack_time, 3),
                    "crit_chance": round(w.crit_chance, 2),
                }
                if w
                else None
            ),
            "average_hit": round(r.average_hit, 1),
            "uses_per_second": round(r.uses_per_second, 3),
            "crit_chance": round(r.crit_chance, 2),
            "crit_bonus": round(r.crit_bonus, 1),
            "breakdown": r.breakdown,
            "not_counted": self.not_counted[:12],
            "notes": self.notes,
        }


class _Evaluator:
    """DPS for one skill given weapon, extra mods and supports; caches gem levels."""

    def __init__(self, spec: SkillSpec, allowance: Sequence[Mod], resist: Dict[str, float]):
        self.spec = spec
        self.allowance = list(allowance)
        self.resist = resist
        self._specs: Dict[int, Optional[SkillSpec]] = {spec.gem_level: spec}
        self.kw = spec.keywords | attr_keywords(spec)

    def spec_at(self, level: int) -> SkillSpec:
        if level not in self._specs:
            self._specs[level] = resolve_skill(self.spec.effect_id, level)
        return self._specs[level] or self.spec

    def level_for(self, weapon: Optional[WeaponStats], extra: Sequence[Mod]) -> int:
        mods = list(extra) + (list(weapon.gem_levels) if weapon else [])
        return self.spec.gem_level + gem_level_bonus(mods, self.kw, self.spec.skill_types)

    def skill_and_mods(
        self, weapon: Optional[WeaponStats], extra: Sequence[Mod]
    ) -> Tuple[Any, List[Mod], int]:
        lvl = self.level_for(weapon, extra)
        sp = self.spec_at(lvl)
        if sp.kind == "attack":
            sb = attack_base(sp, weapon) if weapon else None
        else:
            sb = spell_base(sp)
        mods = self.allowance + list(sp.own_mods) + list(extra)
        if weapon:
            mods += weapon_mods(weapon)
        return sb, mods, lvl

    def dps(
        self, weapon: Optional[WeaponStats], extra: Sequence[Mod], support_mods: Sequence[Mod]
    ) -> float:
        sb, mods, _ = self.skill_and_mods(weapon, extra)
        if sb is None:
            return 0.0
        return compute_hit_dps(sb, mods + list(support_mods), self.resist).dps


def _support_mod_list(supports: Iterable[SupportInfo], skill_types) -> List[Mod]:
    from .v2_support_optimizer import support_mods

    out: List[Mod] = []
    for s in supports:
        out.extend(support_mods(s, frozenset(skill_types))[0])
    return out


def _plain_weapon(item_class: str, character_level: int) -> Optional[WeaponStats]:
    bases = weapon_bases(item_class, top=1, character_level=character_level)
    return build_weapon(bases[0], []) if bases else None


def _weapon_classes(spec: SkillSpec) -> Tuple[str, ...]:
    return spec.weapon_classes if spec.kind == "attack" else CASTER_CLASSES


def optimize_skill(
    spec: SkillSpec,
    allowance: Sequence[Mod] = DEFAULT_ALLOWANCE,
    resist: Optional[Dict[str, float]] = None,
    extra: Sequence[Mod] = (),
    quick: bool = False,
    weapon_classes: Optional[Sequence[str]] = None,
    character_level: int = DEFAULT_LEVEL,
) -> Optional[BuildResult]:
    """Supports and weapon for one skill, with fixed extra (ascendancy) mods."""
    ev = _Evaluator(spec, allowance, resist or {})
    best: Optional[BuildResult] = None
    craft_kw = dict(top_bases=2, prefix_pool=6, suffix_pool=5) if quick else {}
    for cls in weapon_classes or _weapon_classes(spec):
        weapon = _plain_weapon(cls, character_level)
        if weapon is None:
            continue
        supports: List[SupportInfo] = []
        for _round in range(2):
            sb, mods, _ = ev.skill_and_mods(weapon, extra)
            if sb is None:
                break
            plan = optimize_supports(sb, mods, enemy_resistance=ev.resist)
            supports = plan.supports
            smods = _support_mod_list(supports, spec.skill_types)
            craft = best_weapon(
                cls,
                lambda w: ev.dps(w, extra, smods),
                character_level=character_level,
                **craft_kw,
            )
            if craft is None:
                break
            weapon = craft.weapon
            if quick:
                break
        sb, mods, lvl = ev.skill_and_mods(weapon, extra)
        if sb is None:
            continue
        plan = optimize_supports(sb, mods, enemy_resistance=ev.resist)
        res = compute_hit_dps(
            sb, mods + _support_mod_list(plan.supports, spec.skill_types), ev.resist
        )
        if best is None or res.dps > best.dps:
            best = BuildResult(
                skill=spec.name,
                kind=spec.kind,
                gem_level=lvl,
                dps=res.dps,
                result=res,
                supports=plan.names,
                weapon=weapon,
                notes=list(spec.notes),
            )
    return best


def candidate_skills(
    kinds: Sequence[str] = ("spell", "attack"), gem_level: int = DEFAULT_GEM_LEVEL
) -> List[SkillSpec]:
    """Every rankable active gem (sustained single-target hits)."""
    out: List[SkillSpec] = []
    seen = set()
    for eid, meta in list_player_hit_skills():
        spec = resolve_skill(eid, gem_level)
        if spec is None or spec.kind not in kinds or spec.name in seen:
            continue
        if not_ranked_reason(spec):
            continue
        if (meta.get("tier") or 0) < 1:
            continue
        seen.add(spec.name)
        out.append(spec)
    return out


def rank_builds(
    top_n: int = 5,
    kinds: Sequence[str] = ("spell", "attack"),
    enemy_resistance: Optional[Dict[str, float]] = None,
    gem_level: int = DEFAULT_GEM_LEVEL,
    screen_keep: int = 12,
    ascendancy_keep: int = 3,
    skills: Optional[Sequence[str]] = None,
    allowance: Sequence[Mod] = DEFAULT_ALLOWANCE,
    progress: Optional[Callable[[str], None]] = None,
    character_level: int = DEFAULT_LEVEL,
) -> Dict[str, Any]:
    """Top builds by sustained single-target hit DPS, with stated assumptions."""
    t0 = time.time()
    resist = enemy_resistance or {}
    skipped: List[Dict[str, str]] = []
    if skills:
        specs = []
        for name in skills:
            spec = resolve_skill(name, gem_level)
            if spec:
                reason = not_ranked_reason(spec)
            else:
                reason = why_no_hit(name) or "no player skill with a hit has this name"
            if reason:
                skipped.append({"skill": spec.name if spec else str(name), "reason": reason})
            elif spec.kind in kinds:
                specs.append(spec)
            else:
                skipped.append(
                    {"skill": spec.name, "reason": f"left out by kinds ({', '.join(kinds)})"}
                )
    else:
        specs = candidate_skills(kinds, gem_level)

    # Stage 1: quick screen without ascendancy
    screened: List[Tuple[float, SkillSpec]] = []
    for spec in specs:
        r = optimize_skill(spec, allowance, resist, quick=True, character_level=character_level)
        if r:
            screened.append((r.dps, spec))
    screened.sort(key=lambda x: -x[0])
    finalists = [s for _, s in screened[: max(screen_keep, top_n)]]
    if progress:
        progress(f"screened {len(screened)} skills in {time.time() - t0:.0f}s")

    # Stage 2: ascendancies, then full weapon + support search
    asc_map = ascendancy_classes()
    results: List[BuildResult] = []
    for spec in finalists:
        base = optimize_skill(spec, allowance, resist, character_level=character_level)
        if base is None:
            continue
        ev = _Evaluator(spec, allowance, resist)
        smods = _support_mod_list([s for s in _supports_by_name(base.supports)], spec.skill_types)
        choices = []
        for asc in asc_map:
            ch = best_allocation(asc, lambda m: ev.dps(base.weapon, m, smods))
            choices.append(ch)
        choices.sort(key=lambda c: -c.score)
        best: Optional[BuildResult] = None
        for ch in choices[:ascendancy_keep]:
            r = optimize_skill(
                spec, allowance, resist, extra=ch.mods, character_level=character_level
            )
            if r is None:
                continue
            # supports/weapon moved; re-pick the ascendancy nodes once more
            ev2_smods = _support_mod_list(_supports_by_name(r.supports), spec.skill_types)
            ch2 = best_allocation(ch.ascendancy, lambda m: ev.dps(r.weapon, m, ev2_smods))
            r2 = optimize_skill(
                spec,
                allowance,
                resist,
                extra=ch2.mods,
                weapon_classes=[r.weapon.item_class],
                character_level=character_level,
            )
            if r2 is None:
                continue
            r2.ascendancy = ch2.ascendancy
            r2.base_class = ch2.base_class
            r2.ascendancy_nodes = ch2.node_names
            r2.ascendancy_points = ch2.points_used
            r2.not_counted = ch2.not_counted
            r2.notes += [n.note for n in ch2.nodes if n.note]
            if best is None or r2.dps > best.dps:
                best = r2
        results.append(best or base)
        if progress:
            progress(f"{spec.name}: {results[-1].dps:,.0f}")
    results.sort(key=lambda r: -r.dps)
    return {
        "builds": [r.to_dict() for r in results[:top_n]],
        "screened": [
            {"skill": s.name, "kind": s.kind, "dps": round(d, 1)} for d, s in screened[:30]
        ],
        "skills_considered": len(specs),
        "skipped": skipped,
        "seconds": round(time.time() - t0, 1),
        "assumptions": assumptions(gem_level, character_level),
    }


def _supports_by_name(names: Sequence[str]) -> List[SupportInfo]:
    from .v2_support_optimizer import load_supports

    want = set(names)
    return [s for s in load_supports() if s.name in want]


def assumptions(gem_level: int, character_level: int = DEFAULT_LEVEL) -> List[str]:
    """ASSUMPTIONS with the gem and character level the caller chose."""
    out = list(ASSUMPTIONS)
    if character_level != DEFAULT_LEVEL:
        cap = affix_level_cap(character_level, MAX_MOD_LEVEL)
        out[0] = (
            f"Character level {character_level}: gem level {gem_level} base; the weapon base and "
            f"its affixes (level {cap} at most) are ones this character can wear. Five support "
            "sockets and 8 ascendancy points are still assumed, which a levelling character may "
            "not have yet, and support gems are not checked for when they become available."
        )
        out[3] = out[3].replace(f"item level {MAX_MOD_LEVEL}", f"affix level {cap}")
    elif gem_level != DEFAULT_GEM_LEVEL:
        out[0] = (
            f"Gem level {gem_level} as asked, plus the weapon's levels; 8 ascendancy points. The "
            f"weapon is still one for a level {DEFAULT_LEVEL} character; pass character_level for "
            "one that a lower level can wear."
        )
    return out


ASSUMPTIONS: List[str] = [
    "Character level 80: gem level 18 base (19 needs level 84), 8 ascendancy points.",
    "Single target, every hit lands, enemy resistances 0% unless given, no damage over time,"
    " ailments, extra projectiles, chains or repeats.",
    "Rest of the character is a flat allowance: +100% increased damage and +50% increased"
    " critical hit chance, same for every skill.",
    "Weapon: best 3 prefixes + 3 suffixes at item level 82 (mid rolls), 20% quality,"
    " unique-only bases skipped, at most one '+level of skills' affix (the export has no mod"
    " families). Item class spawn tags are reconstructed (not in the export).",
    "Supports: five, one per family; lineage, spirit, cooldown and life-cost supports left out.",
    "Only unconditional ascendancy stats count, plus two always-on effects (Lich Eldritch"
    " Empowerment, Chronomancer Now and Again). Granted skills and charge/stack effects do not.",
    "Skills: main hit only (first statSet); cooldown, channelled, triggered, minion, totem"
    " and persistent skills are not ranked.",
    "Also not ranked, because one healthy boss cannot be hit with them repeatedly: "
    + "; ".join(f"{k.replace('Player', '')} ({v})" for k, v in NOT_SUSTAINED.items())
    + ".",
]


__all__ = [
    "ASSUMPTIONS",
    "DEFAULT_ALLOWANCE",
    "BuildResult",
    "candidate_skills",
    "optimize_skill",
    "rank_builds",
]
