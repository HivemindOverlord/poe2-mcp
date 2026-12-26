"""
Calculator reconciliation harness — validate our max-hit calc against
Path of Building's own saved results (import_pob ``stats.player``) or, for
older callers, poe.ninja's ``charModel.defensiveStats`` (issue #139).

Max hit is like-for-like with PoB's ``<Type>MaximumHitTaken``: the hit pool
(unreserved life, energy shield, ward, mana under Mind Over Matter) run back
through resistances and armour, with NO evasion or block (PoB's max hit
excludes avoidance). The previous version folded evasion/block into max hit
(2-3x too high) and compared physical EHP to PoB's composite TotalEHP; both
were measured wrong on 36/37 live 1.0 builds (2026-12-15 sweep).

poe.ninja's ``charModel`` payload ships its OWN computed defensive numbers
for the exact character build it returns. Since that's *character data*
(allowed by data policy, not game mechanics), it makes a zero-policy-risk
regression oracle for our local calculators.

This module is intentionally a light helper with no SQLAlchemy / no async /
no MCP-server imports — pure stat-shaping + delta math. Callers feed in a
``charModel`` dict (loaded from a fixture or returned by the character
fetcher) or import_pob ``stats.player``; the harness produces a per-stat report
with our value, poe.ninja's value, the delta, and a within-tolerance flag.

Acceptance criteria for #139:
  - Per-stat diff table vs ``defensiveStats``                    [shipped]
  - Runs against an offline fixture corpus                        [shipped via tests]
  - Tolerances configurable, meaningful deltas fail               [shipped]
  - ``breakdowns.stats`` multiplier reconciliation                [deferred -
    needs trace_dps_calculation refactor; out of this PR's scope]
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

try:
    from .ehp_calculator import (
        DefensiveStats,
        ThreatProfile,
    )
except ImportError:
    from src.calculator.ehp_calculator import (
        DefensiveStats,
        ThreatProfile,
    )

logger = logging.getLogger(__name__)


# Default per-stat tolerances (percent). Picked generously enough to absorb
# the genuine model differences (PoE2's full layered-defense math vs.
# whatever shortcut poe.ninja uses), but tight enough that a real bug
# in our calc moves a stat outside the band.
DEFAULT_TOLERANCE_PCT: Dict[str, float] = {
    "physical_max_hit": 15.0,
    "fire_max_hit": 15.0,
    "cold_max_hit": 15.0,
    "lightning_max_hit": 15.0,
    "chaos_max_hit": 15.0,
}


@dataclass
class StatDelta:
    """One row of the reconciliation report.

    Attributes:
        stat: Stat name (matches DEFAULT_TOLERANCE_PCT key).
        our_value: Value computed by our local calculator.
        oracle_value: Value reported by poe.ninja's ``defensiveStats``.
        abs_delta: ``|our - oracle|``.
        pct_delta: ``abs_delta / max(|oracle|, 1) * 100``.
        tolerance_pct: Tolerance band applied to this stat.
        within_tolerance: ``pct_delta <= tolerance_pct``.
    """

    stat: str
    our_value: float
    oracle_value: float
    abs_delta: float
    pct_delta: float
    tolerance_pct: float
    within_tolerance: bool


@dataclass
class ReconciliationReport:
    """Full output of a reconciliation run.

    Attributes:
        char_name: Echo of ``charModel.name`` if present (handy for logs).
        deltas: One ``StatDelta`` per reconciled stat (skips stats absent
            from the oracle).
        all_within_tolerance: True iff every delta is within its band.
        skipped: List of stat names not present in the oracle.
    """

    char_name: Optional[str]
    deltas: List[StatDelta] = field(default_factory=list)
    all_within_tolerance: bool = True
    skipped: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


# PoB constants, per PoB2 src/Modules/Data.lua (commit 76a451c47):
# data.misc.ArmourRatio = 10; DamageReductionCap reads the game's
# characterConstants "maximum_physical_damage_reduction_%" (90).
ARMOUR_RATIO = 10.0
MAX_PHYSICAL_DR_PCT = 90.0
# Keeps e.g. 2800 / 0.28 = 9999.999... from flooring one short
FLOOR_EPSILON = 1e-6

# Composite EHP is reported by both oracles but has no like-for-like local value.
TOTAL_EHP_NOTE = (
    "TotalEHP / effectiveHealthPool is PoB's composite over all damage types "
    "including evasion, block and other avoidance; there is no like-for-like "
    "local value, so it is shown but not compared."
)


def hit_pool(
    life: float,
    energy_shield: float = 0.0,
    ward: float = 0.0,
    mana: float = 0.0,
    mom_percent: float = 0.0,
    chaos: bool = False,
) -> float:
    """Total pool a single hit must get through, per PoB's maximum-hit model.

    Per PoB2 src/Modules/CalcDefence.lua (commit 76a451c47):
    - Mind Over Matter (``sharedMoMHitPool``): with M% of damage taken from
      mana before life, life covers ``min(life, protected)/(1-M)`` where
      ``protected = mana/M*(1-M)``; at M >= 100 the pool is life + mana.
    - Energy shield is added on top; chaos damage removes ES at double rate
      (``chaosESMultiplier = 2``), so it counts half against chaos.
    - Ward is added last ("maximum hit taken" block).
    ``life`` and ``mana`` should be the unreserved amounts (PoB uses
    LifeRecoverable and ManaUnreserved).
    """
    life = max(life, 0.0)
    mana = max(mana, 0.0)
    mom = min(max(mom_percent, 0.0), 100.0) / 100.0
    if mom >= 1.0:
        pool = life + mana
    elif mom > 0.0:
        protected = mana / mom * (1.0 - mom)
        pool = max(life - protected, 0.0) + min(life, protected) / (1.0 - mom)
    else:
        pool = life
    pool += max(energy_shield, 0.0) / (2.0 if chaos else 1.0)
    return pool + max(ward, 0.0)


def max_hit_taken(
    pool: float,
    resist_pct: float = 0.0,
    armour: float = 0.0,
    max_dr_pct: float = MAX_PHYSICAL_DR_PCT,
    enemy_pen_pct: float = 0.0,
) -> float:
    """Largest raw hit the pool survives, ignoring avoidance.

    Per PoB2 src/Modules/CalcDefence.lua "maximum hit taken" (commit 76a451c47),
    with no conversion, flat reduction, overwhelm or damage-taken multipliers:
    solve ``RAW * (1 - armour/(armour + ArmourRatio*RAW)) * (1 - res) = pool``
    as the quadratic PoB uses, then clamp between the no-armour hit and the
    hit at the damage-reduction cap. For non-physical damage pass only the
    share of armour that applies to it (0 without such a modifier).

    ``enemy_pen_pct`` lowers a positive resistance, never below 0 (per PoB
    ``resMult`` in the same file).
    """
    if resist_pct > 0:
        resist_pct = max(resist_pct - enemy_pen_pct, 0.0)
    resist_mult = 1.0 - resist_pct / 100.0
    if pool <= 0 or resist_mult <= 0:
        return float("inf") if pool > 0 else 0.0
    effective_pool = pool / resist_mult
    no_dr_max_hit = effective_pool
    if armour <= 0:
        return math.floor(no_dr_max_hit + FLOOR_EPSILON)
    a = ARMOUR_RATIO
    b = -effective_pool * ARMOUR_RATIO
    c = -effective_pool * armour
    raw = (math.sqrt(max(b * b - 4 * a * c, 0.0)) - b) / (2 * a)
    max_dr_max_hit = no_dr_max_hit / (1.0 - max_dr_pct / 100.0)
    return math.floor(max(min(raw, max_dr_max_hit), no_dr_max_hit) + FLOOR_EPSILON)


# Elemental penetration PoB gives the enemy, per PoB2 src/Modules/ConfigOptions.lua
# "enemyIsBoss" with data.misc.pinnacleBossPen / uberBossPen in src/Modules/Data.lua
# (commit 76a451c47). PoB's default enemy is a Pinnacle boss.
BOSS_ELEMENTAL_PEN_PCT = {"None": 0.0, "Boss": 0.0, "Pinnacle": 3.0, "Uber": 8.0}
DEFAULT_ENEMY = "Pinnacle"

ELEMENTS = ("fire", "cold", "lightning")

_ARMOUR_APPLIES_RE = re.compile(
    r"^(Body Armour grants )?\+?(\d+(?:\.\d+)?)% of Armour also applies to "
    r"(Fire|Cold|Lightning|Elemental|Chaos) Damage$",
    re.IGNORECASE,
)
_MANA_BEFORE_LIFE_RE = re.compile(
    r"^(?:(\d+(?:\.\d+)?)%|(All)) (?:of )?Damage is taken from Mana before Life$",
    re.IGNORECASE,
)


@dataclass
class DefenceModifiers:
    """Modifiers PoB's max hit uses that are not among its saved stats."""

    enemy_pen: Dict[str, float] = field(default_factory=dict)
    armour_applies: Dict[str, float] = field(default_factory=dict)
    mana_before_life_pct: float = 0.0


def enemy_penetration(config: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """Enemy penetration per element from a PoB config (import_pob ``config``):
    the value typed in, else the default of the chosen enemy."""
    config = config or {}
    enemy = str(config.get("enemyIsBoss") or DEFAULT_ENEMY)
    default = BOSS_ELEMENTAL_PEN_PCT.get(enemy, BOSS_ELEMENTAL_PEN_PCT[DEFAULT_ENEMY])
    result: Dict[str, float] = {}
    for element in ELEMENTS:
        typed = _finite(config.get(f"enemy{element.capitalize()}Pen"))
        result[element] = default if typed is None else typed
    return result


def defence_modifiers(
    stat_lines: Iterable[str],
    config: Optional[Dict[str, Any]] = None,
    has_body_armour: bool = True,
) -> DefenceModifiers:
    """Read the max-hit modifiers from a build's stat lines (allocated passives
    and equipped items). Only unconditional lines count: PoB's own condition
    toggles are not evaluated here."""
    armour_applies = {name: 0.0 for name in (*ELEMENTS, "chaos")}
    mana_pct = 0.0
    for line in stat_lines:
        text = line.strip()
        match = _ARMOUR_APPLIES_RE.match(text)
        if match:
            if match.group(1) and not has_body_armour:
                continue
            target = match.group(3).lower()
            for name in ELEMENTS if target == "elemental" else (target,):
                armour_applies[name] += float(match.group(2))
            continue
        match = _MANA_BEFORE_LIFE_RE.match(text)
        if match:
            mana_pct += 100.0 if match.group(2) else float(match.group(1))
    return DefenceModifiers(
        enemy_pen=enemy_penetration(config),
        armour_applies=armour_applies,
        mana_before_life_pct=min(mana_pct, 100.0),
    )


def build_defensive_stats_from_charmodel(char_model: Dict[str, Any]) -> DefensiveStats:
    """Adapt a poe.ninja ``charModel`` (or its embedded ``defensiveStats`` sub-dict)
    into our internal ``DefensiveStats`` dataclass.

    poe.ninja's field names are camelCase and slightly different from ours;
    this maps the known overlaps. Unknown / 0.5-specific fields (e.g.
    ``runicWard``) are passed through where the dataclass has a slot for
    them, defaulted otherwise.

    Args:
        char_model: A full ``charModel`` dict OR its inner ``defensiveStats``
            sub-dict (auto-detected via key probe).

    Returns:
        A populated ``DefensiveStats``.
    """
    if "defensiveStats" in char_model:
        ds = char_model["defensiveStats"]
    else:
        ds = char_model

    # poe.ninja uses British spelling ("armour") and stores resistances
    # as percentages already.
    return DefensiveStats(
        life=float(ds.get("life", 0.0)),
        energy_shield=float(ds.get("energyShield", ds.get("energy_shield", 0.0))),
        runic_ward=float(ds.get("runicWard", ds.get("runic_ward", 0.0))),
        armor=float(ds.get("armour", ds.get("armor", 0.0))),
        evasion=float(ds.get("evasion", 0.0)),
        block_chance=float(ds.get("block", ds.get("blockChance", 0.0))),
        fire_res=float(ds.get("fireResistance", ds.get("fire_res", 0.0))),
        cold_res=float(ds.get("coldResistance", ds.get("cold_res", 0.0))),
        lightning_res=float(ds.get("lightningResistance", ds.get("lightning_res", 0.0))),
        chaos_res=float(ds.get("chaosResistance", ds.get("chaos_res", 0.0))),
    )


def _finite(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _compare_max_hits(
    report: ReconciliationReport,
    ours: Dict[str, float],
    oracle: Dict[str, Any],
    tolerances: Dict[str, float],
) -> None:
    """Add one StatDelta per damage type the oracle reports as a finite number."""
    for stat, our_value in ours.items():
        if stat not in oracle or oracle[stat] is None:
            report.skipped.append(stat)
            continue
        oracle_val = _finite(oracle[stat])
        if oracle_val is None:
            report.skipped.append(stat)
            report.notes.append(f"{stat}: oracle value is {oracle[stat]!r} (e.g. immunity)")
            continue
        abs_d = abs(our_value - oracle_val)
        pct = abs_d / max(abs(oracle_val), 1.0) * 100.0
        tol = tolerances.get(stat, 15.0)
        within = pct <= tol
        report.deltas.append(
            StatDelta(
                stat=stat,
                our_value=our_value,
                oracle_value=oracle_val,
                abs_delta=abs_d,
                pct_delta=pct,
                tolerance_pct=tol,
                within_tolerance=within,
            )
        )
        if not within:
            report.all_within_tolerance = False


def local_max_hits(
    life: float,
    energy_shield: float,
    armour: float,
    resists: Dict[str, float],
    ward: float = 0.0,
    mana: float = 0.0,
    mom_percent: float = 0.0,
    enemy_pen: Optional[Dict[str, float]] = None,
    armour_applies: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Our max hit per damage type, keyed like DEFAULT_TOLERANCE_PCT.

    ``enemy_pen`` is enemy penetration and ``armour_applies`` the percentage of
    armour that also applies, both per damage type.
    """
    pen = enemy_pen or {}
    applies = armour_applies or {}
    pool = hit_pool(life, energy_shield, ward, mana, mom_percent)
    chaos_pool = hit_pool(life, energy_shield, ward, mana, mom_percent, chaos=True)
    result = {"physical_max_hit": max_hit_taken(pool, 0.0, armour)}
    for name in (*ELEMENTS, "chaos"):
        result[f"{name}_max_hit"] = max_hit_taken(
            chaos_pool if name == "chaos" else pool,
            resists.get(name, 0.0),
            armour * applies.get(name, 0.0) / 100.0,
            enemy_pen_pct=pen.get(name, 0.0),
        )
    return result


def _shared_shortfall_pct(deltas: List[StatDelta]) -> Optional[float]:
    """Percent we are below the oracle when every damage type is short by the
    same share (within 2 points, over 5%), else None."""
    gaps = [100.0 * (1.0 - d.our_value / d.oracle_value) for d in deltas if d.oracle_value > 0]
    if len(gaps) < 4 or min(gaps) <= 5.0 or max(gaps) - min(gaps) > 2.0:
        return None
    return sum(gaps) / len(gaps)


def reconcile_pob_stats(
    player: Dict[str, Any],
    mom_percent: float = 0.0,
    tolerance_pct: Optional[Dict[str, float]] = None,
    name: Optional[str] = None,
    modifiers: Optional[DefenceModifiers] = None,
) -> ReconciliationReport:
    """Reconcile our max-hit model against PoB's saved stats (import_pob
    ``stats.player``): <Type>MaximumHitTaken per damage type.

    Inputs are PoB's own pools: LifeRecoverable (falls back to
    LifeUnreserved/Life), EnergyShieldRecoveryCap (falls back to EnergyShield), Ward, ManaUnreserved, Armour and the
    capped resistances. ``mom_percent`` is the share of damage taken from
    mana before life (Mind Over Matter). ``modifiers`` carries what PoB does
    not save as a stat (see ``defence_modifiers``); without it the enemy is
    PoB's default Pinnacle boss.
    """
    modifiers = modifiers or DefenceModifiers(enemy_pen=enemy_penetration(None))
    tolerances = {**DEFAULT_TOLERANCE_PCT, **(tolerance_pct or {})}
    report = ReconciliationReport(char_name=name)

    def stat(*keys: str) -> float:
        for key in keys:
            value = _finite(player.get(key))
            if value is not None:
                return value
        return 0.0

    life = stat("LifeRecoverable", "LifeUnreserved", "Life")
    ours = local_max_hits(
        life=life,
        # PoB's hit pool adds EnergyShieldRecoveryCap, not EnergyShield
        energy_shield=stat("EnergyShieldRecoveryCap", "EnergyShield"),
        armour=stat("Armour"),
        resists={
            "fire": stat("FireResist"),
            "cold": stat("ColdResist"),
            "lightning": stat("LightningResist"),
            "chaos": stat("ChaosResist"),
        },
        ward=stat("Ward"),
        mana=stat("ManaUnreserved", "Mana"),
        mom_percent=mom_percent,
        enemy_pen=modifiers.enemy_pen,
        armour_applies=modifiers.armour_applies,
    )
    oracle = {
        f"{dmg.lower()}_max_hit": player.get(f"{dmg}MaximumHitTaken")
        for dmg in ("Physical", "Fire", "Cold", "Lightning", "Chaos")
    }
    _compare_max_hits(report, ours, oracle, tolerances)
    if mom_percent:
        report.notes.append(f"{mom_percent:g}% of damage taken from Mana before Life")
    pen_text = ", ".join(f"{k} {v:g}%" for k, v in modifiers.enemy_pen.items() if v)
    if pen_text:
        report.notes.append(f"Enemy penetration in this PoB config: {pen_text}")
    armour_text = ", ".join(f"{k} {v:g}%" for k, v in modifiers.armour_applies.items() if v)
    if armour_text:
        report.notes.append(f"Armour also applies to: {armour_text}")
    if player.get("TotalEHP") is not None:
        report.notes.append(f"PoB TotalEHP {player['TotalEHP']}: {TOTAL_EHP_NOTE}")
    shared_gap = _shared_shortfall_pct(report.deltas)
    if shared_gap is not None:
        report.notes.append(
            f"Every damage type is about {shared_gap:.0f}% below PoB. One layer that "
            "covers all damage is missing from this model, such as less damage taken "
            "from a buff, guard, or totem/companion life. Use PoB's numbers."
        )
    report.notes.append(
        "Not modelled: damage-taken multipliers, guard/aegis, damage taken as "
        "another type, non-armour physical reduction, and conditional or "
        "jewel-granted passive modifiers; builds that rely on them fall outside "
        "tolerance."
    )
    return report


def reconcile_defensive_stats(
    char_model: Dict[str, Any],
    threat: Optional[ThreatProfile] = None,
    tolerance_pct: Optional[Dict[str, float]] = None,
) -> ReconciliationReport:
    """Legacy poe.ninja path: reconcile our max hits against a charModel's
    ``defensiveStats`` (or that sub-dict directly).

    ``threat`` is accepted for backward compatibility and ignored: max hit
    does not depend on attacker accuracy, and evasion/block are not part of it.
    poe.ninja's ``effectiveHealthPool`` is PoB's composite TotalEHP, so it is
    noted, not compared. poe.ninja supplies no mana, so Mind Over Matter
    cannot be modelled on this path.
    """
    oracle = char_model.get("defensiveStats", char_model)
    tolerances = {**DEFAULT_TOLERANCE_PCT, **(tolerance_pct or {})}
    stats = build_defensive_stats_from_charmodel(char_model)
    name = char_model.get("name") if isinstance(char_model.get("name"), str) else None
    report = ReconciliationReport(char_name=name)

    ours = local_max_hits(
        life=stats.life,
        energy_shield=stats.energy_shield,
        armour=stats.armor,
        resists={
            "fire": stats.fire_res,
            "cold": stats.cold_res,
            "lightning": stats.lightning_res,
            "chaos": stats.chaos_res,
        },
        ward=stats.runic_ward,
    )
    keyed_oracle = {
        f"{dmg}_max_hit": oracle.get(f"{dmg}MaximumHitTaken")
        for dmg in ("physical", "fire", "cold", "lightning", "chaos")
        if f"{dmg}MaximumHitTaken" in oracle
    }
    _compare_max_hits(report, ours, keyed_oracle, tolerances)
    if "effectiveHealthPool" in oracle:
        report.notes.append(
            f"effectiveHealthPool {oracle['effectiveHealthPool']}: {TOTAL_EHP_NOTE}"
        )
    return report


def format_report(report: ReconciliationReport) -> str:
    """Render a ``ReconciliationReport`` as a fixed-width text table."""
    if not report.deltas:
        return f"Reconciliation: no deltas computed (skipped={report.skipped})"
    lines = []
    if report.char_name:
        lines.append(f"Reconciliation report for: {report.char_name}")
    lines.append(
        f"{'Stat':<24}{'Ours':>12}{'Oracle':>12}{'AbsDelta':>12}" f"{'Pct%':>10}{'Tol%':>8} OK?"
    )
    lines.append("-" * 84)
    for d in report.deltas:
        flag = "yes" if d.within_tolerance else "NO "
        lines.append(
            f"{d.stat:<24}{d.our_value:>12.1f}{d.oracle_value:>12.1f}"
            f"{d.abs_delta:>12.1f}{d.pct_delta:>9.1f}%{d.tolerance_pct:>7.1f}% {flag}"
        )
    if report.skipped:
        lines.append(f"Skipped (not in oracle): {', '.join(report.skipped)}")
    for note in report.notes:
        lines.append(f"Note: {note}")
    status = "PASS" if report.all_within_tolerance else "FAIL"
    lines.append(f"Overall: {status}")
    return "\n".join(lines)
