"""
Support gem optimizer fed by the 1.0 support data.

Inputs per support (data/game/support_gems/support_gems.json + the
matching record in skill_gems_v2.json):
  * require_skill_types / exclude_skill_types (RPN) -> compatibility
  * gem_family -> at most one support per family (tiers I/II/III share one)
  * spirit_cost > 0 -> spirit/buff supports, left out of damage links
  * tier 0 -> lineage (unique drop) and unreleased supports, off by default
  * cooldown / move-to-use / life-per-use supports -> off by default
    (sustained DPS ranking; pass sustained_only=False to allow them)
  * statSets[0] constantStats/stats + statMap -> unconditional Mods

Search: beam search over up to five supports, scored with the shared hit
model (calculator.v2_damage_model), so supports interact properly with
the skill, gear and ascendancy (e.g. Controlled Destruction's "cannot
crit" is weighed against the crit the rest of the build brings).

Not modelled (their damage gain is 0 here, so they are never picked for
damage): extra projectiles/chains/repeats/echo-style multi-hits that are
not plain more-damage or more-speed stats, DoT and ailment supports, and
any conditional mod (see v2_stat_translate).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from ..calculator.v2_damage_model import DpsResult, Mod, SkillBase, compute_hit_dps
from ..calculator.v2_stat_translate import rpn_matches, statset_mods, statset_values

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parent.parent.parent
_SUPPORT_PATH = _REPO / "data" / "game" / "support_gems" / "support_gems.json"
_SKILLS_PATH = _REPO / "data" / "game" / "skill_gems" / "skill_gems_v2.json"


@dataclass
class SupportInfo:
    support_id: str
    name: str
    families: Tuple[str, ...]
    tier: int
    spirit_cost: int
    require: List[str]
    exclude: List[str]
    statset: Optional[Dict[str, Any]]


@dataclass
class SupportPlan:
    supports: List[SupportInfo]
    result: DpsResult
    baseline_dps: float
    candidates_considered: int
    skipped_conditions: List[str] = field(default_factory=list)

    @property
    def names(self) -> List[str]:
        return [s.name for s in self.supports]


_SUPPORTS: Optional[List[SupportInfo]] = None
_MOD_CACHE: Dict[Tuple[str, FrozenSet[str], bool], Tuple[List[Mod], List[str]]] = {}


def _load_json(path: Path) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # missing extraction -> optimizer reports no supports
        logger.warning(f"Could not read {path}: {e}")
        return {}


def load_supports(skills: Optional[Dict[str, Any]] = None) -> List[SupportInfo]:
    """Read and cache the 1.0 support list joined to its v2 statSet."""
    global _SUPPORTS
    if _SUPPORTS is not None:
        return _SUPPORTS
    sup = _load_json(_SUPPORT_PATH).get("support_gems") or {}
    if skills is None:
        skills = _load_json(_SKILLS_PATH).get("skills") or {}
    out: List[SupportInfo] = []
    for sid, rec in sup.items():
        v2 = skills.get(sid) or {}
        sets = v2.get("statSets") or []
        out.append(
            SupportInfo(
                support_id=sid,
                name=v2.get("name") or rec.get("gem_name") or rec.get("name") or sid,
                families=tuple(rec.get("gem_family") or [sid]),
                tier=int(rec.get("tier") or 0),
                spirit_cost=int(rec.get("spirit_cost") or 0),
                require=list(rec.get("require_skill_types") or []),
                exclude=list(rec.get("exclude_skill_types") or []),
                statset=sets[0] if sets else None,
            )
        )
    _SUPPORTS = out
    return out


def reset_cache() -> None:
    """Testing hook."""
    global _SUPPORTS
    _SUPPORTS = None
    _MOD_CACHE.clear()


# Supports whose damage only works in bursts or at a cost we cannot keep
# paying (a cooldown, "move before you can use it", life per use).
_UNSUSTAINED_RE = re.compile(r"cooldown|skill_unusable_until|sacrifice_%_life")


def unsustained_reason(support: SupportInfo) -> Optional[str]:
    """Why a support is left out of sustained-DPS links, or None."""
    if support.statset is None:
        return None
    for sid in statset_values(support.statset, 0):
        if _UNSUSTAINED_RE.search(sid):
            return sid
    return None


def is_compatible(support: SupportInfo, skill_types: Set[str]) -> bool:
    if support.require and not rpn_matches(support.require, skill_types):
        return False
    if support.exclude and rpn_matches(support.exclude, skill_types):
        return False
    return True


def support_mods(
    support: SupportInfo, skill_types: FrozenSet[str], vs_unique: bool = True
) -> Tuple[List[Mod], List[str]]:
    key = (support.support_id, skill_types, vs_unique)
    if key not in _MOD_CACHE:
        if support.statset is None:
            _MOD_CACHE[key] = ([], [])
        else:
            mods, skipped = statset_mods(
                support.statset, 0, set(skill_types), vs_unique, source=support.name
            )
            _MOD_CACHE[key] = (mods, skipped)
    return _MOD_CACHE[key]


def optimize_supports(
    skill: SkillBase,
    base_mods: List[Mod],
    max_supports: int = 5,
    beam_width: int = 24,
    enemy_resistance: Optional[Dict[str, float]] = None,
    vs_unique: bool = True,
    exclude_ids: Sequence[str] = (),
    include_lineage: bool = False,
    sustained_only: bool = True,
) -> SupportPlan:
    """Best support set (by hit DPS) for one skill under fixed other mods."""
    types = frozenset(skill.skill_types)
    baseline = compute_hit_dps(skill, base_mods, enemy_resistance)

    cands: List[Tuple[SupportInfo, List[Mod]]] = []
    skipped: List[str] = []
    for s in load_supports():
        if s.support_id in exclude_ids or s.spirit_cost > 0:
            continue
        if s.tier < 1 and not include_lineage:
            continue  # tier 0 = lineage (unique) and unreleased supports
        if not is_compatible(s, set(types)):
            continue
        if sustained_only and unsustained_reason(s):
            continue
        mods, why = support_mods(s, types, vs_unique)
        skipped.extend(why)
        if mods:
            cands.append((s, mods))

    # Pre-rank by solo gain; keep the useful ones (plus anything that may
    # pay off in combination, e.g. gain-as with an element multiplier).
    scored = []
    for s, mods in cands:
        d = compute_hit_dps(skill, base_mods + mods, enemy_resistance).dps
        scored.append((d, s, mods))
    scored.sort(key=lambda x: -x[0])
    pool = [(s, m) for d, s, m in scored if d > baseline.dps * 0.90][:45]

    # Beam search; states are (dps, chosen indexes, families used)
    beam: List[Tuple[float, Tuple[int, ...], FrozenSet[str]]] = [(baseline.dps, (), frozenset())]
    best = beam[0]
    for _ in range(max_supports):
        nxt: Dict[Tuple[int, ...], Tuple[float, Tuple[int, ...], FrozenSet[str]]] = {}
        for _, chosen, fams in beam:
            for i, (s, _m) in enumerate(pool):
                if i in chosen or fams & set(s.families):
                    continue
                key = tuple(sorted(chosen + (i,)))
                if key in nxt:
                    continue
                mods = base_mods + [m for j in key for m in pool[j][1]]
                d = compute_hit_dps(skill, mods, enemy_resistance).dps
                nxt[key] = (d, key, fams | set(s.families))
        if not nxt:
            break
        beam = sorted(nxt.values(), key=lambda x: -x[0])[:beam_width]
        if beam[0][0] > best[0]:
            best = beam[0]

    chosen = [pool[i] for i in best[1]]
    chosen.sort(key=lambda sm: sm[0].name)
    mods = base_mods + [m for _, ms in chosen for m in ms]
    result = compute_hit_dps(skill, mods, enemy_resistance)
    return SupportPlan(
        supports=[s for s, _ in chosen],
        result=result,
        baseline_dps=baseline.dps,
        candidates_considered=len(cands),
        skipped_conditions=sorted(set(skipped))[:40],
    )
