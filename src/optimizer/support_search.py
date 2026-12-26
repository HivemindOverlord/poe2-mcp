"""
Best support gems for the main skill, measured in a running Path of Building.

Supports chosen before the gear is finished are often wrong afterwards: in the
2026-12 build sweep, re-choosing them on the crafted gear added 16% to a
Skyfall build that had already been through support optimisation once. This
search does that step for the build open in PoB (or given XML).

Search:
  1. screen    every support whose game skill types fit the main skill
               (support_validation.support_applies) is measured added to the
               build's own supports; the ``pool_size`` that raise DPS most,
               plus the build's own supports, form the pool
  2. descend   coordinate descent over the support slots: each pass tries
               every pool support in every slot and keeps a change only if it
               raises DPS by more than MIN_GAIN; run twice, from the build's
               own supports and from an empty group, best result kept
  3. verify    the best set is applied, the build is saved and reloaded, and
               the reloaded numbers must still pass the rules

Supports that grant a skill (Doedre's Undoing grants Dark Consequences) are
locked in place: removing one would change the skill being measured.

Every candidate must pass the gear search's validity rules against the build
as it was before the search (gear_upgrade.reject_reason): EHP >= 90%, no new
attribute shortfall, skill costs still sustained.

Data flow:
    data/game/support_gems/support_gems.json + skill_gems (support_validation)
    --support_pool()--> candidate supports for the main skill's types
    --SupportScorer.score() (set_group_supports in place, re-show the skill,
    get_output)--> outputs --reject_reason()--> screen --> descent
    --verify (get_build + reload)--> report --format_support_report()--> markdown

Ported from the 2026-12 build-sweep prototypes optimize_real_v1,
granted_supports_v1 and final_supports_v1.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from .gear_upgrade import (
        MAX_CONSECUTIVE_ERRORS,
        OUTPUT_KEYS,
        GearSearchError,
        MeasureFailure,
        SkillMeasurer,
        reject_reason,
    )
    from .support_validation import SupportRuleData, load_rule_data, support_applies
except ImportError:  # pragma: no cover - direct execution fallback
    from src.optimizer.gear_upgrade import (  # type: ignore
        MAX_CONSECUTIVE_ERRORS,
        OUTPUT_KEYS,
        GearSearchError,
        MeasureFailure,
        SkillMeasurer,
        reject_reason,
    )
    from src.optimizer.support_validation import (  # type: ignore
        SupportRuleData,
        load_rule_data,
        support_applies,
    )

logger = logging.getLogger(__name__)

MAX_SUPPORTS = 5  # support sockets of a fully socketed skill gem
POOL_SIZE = 20  # supports kept after the single-support screen
MAX_PASSES = 3
MIN_GAIN = 0.002  # a descent step must beat the best so far by 0.2%


@dataclass(frozen=True)
class Support:
    name: str
    level: int
    family: Tuple[str, ...]
    grants: bool

    def gem(self) -> Dict[str, Any]:
        return {"name": self.name, "level": self.level, "quality": 0}


def _support(record: Dict[str, Any]) -> Optional[Support]:
    name = record.get("gem_name") or record.get("name")
    if not name or "[DNT" in name or "Coming Soon" in name:
        return None
    return Support(
        name=name,
        level=int(record.get("max_level") or 1),
        family=tuple(record.get("gem_family") or [name]),
        grants=bool(record.get("grants_skills")),
    )


def all_supports(rules: SupportRuleData) -> Dict[str, Support]:
    """Every named support gem in the game data, by display name."""
    found: Dict[str, Support] = {}
    for record in rules._unique_supports():
        sup = _support(record)
        if sup and sup.name not in found:
            found[sup.name] = sup
    return found


def support_pool(rules: SupportRuleData, skill_name: str) -> Tuple[List[Support], bool]:
    """Supports that may apply to ``skill_name`` (no skill-granting ones).

    Returns (pool, types_known). When the skill's game types are unknown (some
    item- or support-granted skills), every support is returned and the live
    measurement decides: a support PoB does not apply leaves DPS unchanged.
    """
    effects = [effect for effect in rules.find_gem_skills(skill_name) if effect.skill_types]
    pool = []
    for sup in all_supports(rules).values():
        if sup.grants:
            continue
        if effects:
            record = rules.find_support(sup.name) or {}
            if all(
                support_applies(
                    record,
                    set(effect.skill_types),
                    effect.minion_types_unknown,
                    effect.minion_types or (),
                )[0]
                is False
                for effect in effects
            ):
                continue
        pool.append(sup)
    return pool, bool(effects)


class SupportScorer:
    """Swaps the main group's supports in place and reads the main skill's outputs."""

    def __init__(
        self,
        client: Any,
        group: int,
        skill: str,
        locked: Sequence[Support],
        base_out: Dict[str, Any],
    ):
        self.client = client
        self.group = group
        self.skill = skill
        self.locked = list(locked)
        self.base_out = base_out
        self.unresolved: set = set()
        self.evals = 0
        self.errors_in_row = 0

    def _show(self) -> bool:
        skills = (self.client.get_skill_parts(self.group) or {}).get("skills") or []
        k = next((j + 1 for j, s in enumerate(skills) if s.get("name") == self.skill), None)
        if k is None:
            return False
        self.client.set_displayed_skill(self.group, k)
        return True

    def score(self, supports: Sequence[Support]) -> Tuple[Dict[str, Any], str]:
        """(outputs, reject reason); reason "" when the set passes every rule."""
        gems = [s.gem() for s in self.locked + list(supports)]
        self.evals += 1
        try:
            r = self.client.set_group_supports(self.group, gems) or {}
            bad = [g.get("name") for g in (r.get("gems") or []) if not g.get("valid", True)]
            if bad:
                self.unresolved.update(bad)
                self.errors_in_row = 0
                return {}, f"PoB does not know {', '.join(map(str, bad))}"
            if not self._show():
                self.errors_in_row = 0
                return {}, "main skill not shown"
            out = self.client.get_output(OUTPUT_KEYS) or {}
        except Exception as e:  # noqa: BLE001 - one bad set must not end the search
            self.errors_in_row += 1
            if self.errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                raise MeasureFailure(
                    f"{self.errors_in_row} measurements failed in a row; last: {e}"
                ) from e
            return {}, f"{type(e).__name__}: {e}"
        self.errors_in_row = 0
        out = {k: (out.get(k) or 0) for k in OUTPUT_KEYS}
        return out, reject_reason(out, self.base_out)


def _dps(out: Dict[str, Any]) -> float:
    return float(out.get("CombinedDPS") or 0)


def screen(
    scorer: SupportScorer, pool: List[Support], current: List[Support], keep: int
) -> Tuple[List[Support], List[Dict[str, Any]]]:
    """Each support added to the current set; the ``keep`` that raise DPS most.

    Ranked by raw DPS: one support more than the gem has sockets often costs
    more mana than the build can sustain, so the rules are left to the descent,
    which only ever measures sets that fit the sockets.
    """
    rows = []
    for sup in pool:
        out, why = scorer.score(current + [sup])
        rows.append({"support": sup, "dps": _dps(out), "valid": not why, "reject": why})
    ranked = sorted((r for r in rows if r["dps"]), key=lambda r: -r["dps"])
    return [r["support"] for r in ranked[:keep]], rows


def _family_clash(cand: Support, chosen: List[Optional[Support]], slot: int) -> bool:
    return any(s and i != slot and s.family == cand.family for i, s in enumerate(chosen))


def descend(
    scorer: SupportScorer,
    pool: List[Support],
    start: List[Support],
    slots: int,
    max_passes: int = MAX_PASSES,
) -> Tuple[float, List[Support], Dict[str, Any]]:
    """Coordinate descent from ``start``; returns (dps, supports, outputs) of the best valid set."""
    chosen: List[Optional[Support]] = (list(start) + [None] * slots)[:slots]
    out, why = scorer.score([s for s in chosen if s])
    best, best_out = (_dps(out), out) if not why else (0.0, {})
    for _ in range(max_passes):
        improved = False
        for slot in range(slots):
            for cand in pool:
                if cand in chosen or cand.name in scorer.unresolved:
                    continue
                if _family_clash(cand, chosen, slot):
                    continue
                trial = list(chosen)
                trial[slot] = cand
                out, why = scorer.score([s for s in trial if s])
                if not why and _dps(out) > best * (1 + MIN_GAIN):
                    best, best_out, chosen, improved = _dps(out), out, trial, True
        if not improved:
            break
    return best, [s for s in chosen if s], best_out


def _live_supports(
    client: Any, group: int, known: Dict[str, Support]
) -> Tuple[List[Support], List[Support], List[str]]:
    """(plain supports, skill-granting supports, other gem names) enabled in ``group``."""
    groups = (client.get_skills() or {}).get("skillGroups") or []
    live = next((g for g in groups if int(g.get("index") or 0) == group), None)
    if live is None:
        raise GearSearchError(f"Socket group {group} not found in PoB")
    plain, locked, others = [], [], []
    for gem in live.get("gems") or []:
        name = gem.get("name") or ""
        if not name or not gem.get("enabled", True):
            continue
        sup = known.get(name)
        if sup is None:
            others.append(name)
        elif sup.grants:
            locked.append(sup)
        else:
            plain.append(sup)
    return plain, locked, others


def _verify(client: Any, m: SkillMeasurer, base_out: Dict[str, Any]) -> Dict[str, Any]:
    """Save the build as it is now, reload it, and check the rules on the reloaded numbers."""
    xml = (client.get_build("xml") or {}).get("xml")
    if not xml:
        return {"ok": False, "reason": "PoB returned no build XML"}
    out = m.measure(xml)
    why = reject_reason(out, base_out)
    return {
        "ok": not why,
        "reason": why,
        "dps": round(_dps(out)),
        "ehp": round(out.get("TotalEHP") or 0),
    }


def find_best_supports(
    client: Any,
    *,
    xml_text: Optional[str] = None,
    pool_size: int = POOL_SIZE,
    max_supports: int = MAX_SUPPORTS,
    max_passes: int = MAX_PASSES,
    restore: bool = True,
    rules: Optional[SupportRuleData] = None,
    load_timeout: float = 45.0,
    measurer: Optional[SkillMeasurer] = None,
) -> Dict[str, Any]:
    """Search the main skill's best support set in the build open in PoB (or ``xml_text``).

    Returns a dict with the current and best sets, their outputs, the screen,
    the reload check and counts. Raises GearSearchError for unusable input.
    """
    started = time.monotonic()
    original_xml = original_name = None
    if xml_text is None or restore:
        try:
            original_name = (client.ping() or {}).get("build_name")
            original_xml = (client.get_build("xml") or {}).get("xml")
        except Exception as e:  # noqa: BLE001 - fine when xml_text is given
            if xml_text is None:
                raise
            logger.info(f"No open build to restore afterwards: {e}")
    src = xml_text or original_xml
    if not src:
        raise GearSearchError("No build is open in Path of Building (get_build returned no XML)")

    rules = rules or load_rule_data()
    known = all_supports(rules)
    m = measurer or SkillMeasurer(client, load_timeout=load_timeout)
    report: Dict[str, Any] = {}
    try:
        m.measure(src)  # first load of a build can differ slightly from later reloads
        base_out = m.measure(src)
        if not _dps(base_out):
            raise GearSearchError("The build's main skill shows no DPS in PoB")
        group, skill = int(m.group or 1), str(m.skill)
        current, locked, others = _live_supports(client, group, known)
        slots = max(len(current), max_supports - len(locked))
        pool, types_known = support_pool(rules, skill)
        scorer = SupportScorer(client, group, skill, locked, base_out)

        cur_out, cur_why = scorer.score(current)
        kept, rows = screen(scorer, [s for s in pool if s not in current], current, pool_size)
        search_pool = list(dict.fromkeys(current + kept))
        runs = [descend(scorer, search_pool, current, slots, max_passes)]
        runs.append(descend(scorer, search_pool, [], slots, max_passes))
        best_dps, best_set, best_out = max(runs, key=lambda r: r[0])

        cur_dps = _dps(cur_out) if not cur_why else 0.0
        improved = best_dps > cur_dps * (1 + MIN_GAIN)
        check: Dict[str, Any] = {}
        if improved:
            scorer.score(best_set)
            check = _verify(client, m, base_out)
        report = {
            "skill": skill,
            "group": group,
            "base": {"dps": round(_dps(base_out)), "ehp": round(base_out.get("TotalEHP") or 0)},
            "locked": [s.name for s in locked],
            "other_gems": others,
            "slots": slots,
            "current": {
                "supports": [s.name for s in current],
                "dps": round(_dps(cur_out)),
                "reject": cur_why,
            },
            "best": {
                "supports": [{"name": s.name, "level": s.level} for s in best_set],
                "dps": round(best_dps),
                "ehp": round(best_out.get("TotalEHP") or 0),
            },
            "improved": improved,
            "verify": check,
            "types_known": types_known,
            "pool": len(pool),
            "screen_top": [
                {"support": r["support"].name, "dps": round(r["dps"])}
                for r in sorted(rows, key=lambda r: -r["dps"])
                if r["dps"]
            ][:pool_size],
            "unresolved": sorted(scorer.unresolved),
            "evaluations": scorer.evals,
        }
    finally:
        if restore and original_xml:
            try:
                client.load_build(xml=original_xml, name=original_name or "Restored build")
                report["restored"] = True
            except Exception as e:  # noqa: BLE001 - report, do not mask the result
                report["restored"] = False
                report["restore_error"] = str(e)
    report["loads"] = m.loads
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


def _gain(new: float, old: float) -> str:
    return f"{(new / old - 1) * 100:+.1f}%" if old else "n/a"


def format_support_report(report: Dict[str, Any]) -> str:
    """Markdown summary of a find_best_supports() result."""
    base, cur, best = report["base"], report["current"], report["best"]
    out = [
        f"# Support search: {report['skill']}",
        "",
        f"Current build: {base['dps']:,} DPS, {base['ehp']:,} EHP. Socket group "
        f"{report['group']}, {report['slots']} support slots searched.",
    ]
    if report["locked"]:
        out.append(f"Kept in place (they grant the skill): {', '.join(report['locked'])}.")
    pool_note = "" if report["types_known"] else " (skill types unknown: every support screened)"
    out += [
        f"{report['pool']} supports fit the skill{pool_note}; the "
        f"{len(report['screen_top'])} that add most to the current set, plus the current "
        "ones, were searched. "
        f"{report['evaluations']} measurements and {report['loads']} PoB loads in "
        f"{report['seconds']} s.",
        "",
        f"Current supports: {', '.join(cur['supports']) or 'none'}: {cur['dps']:,} DPS"
        + (f" (fails the rules: {cur['reject']})" if cur["reject"] else ""),
    ]
    names = ", ".join(f"{s['name']} (level {s['level']})" for s in best["supports"])
    if not report["improved"]:
        out += ["", "No valid support set beats the current one by more than 0.2%."]
        if best["supports"]:
            out.append(f"Best found: {names}: {best['dps']:,} DPS.")
    else:
        check = report.get("verify") or {}
        out += [
            f"Best supports: {names}: {best['dps']:,} DPS "
            f"({_gain(best['dps'], cur['dps'] or base['dps'])}), {best['ehp']:,} EHP.",
        ]
        if check.get("ok"):
            out.append(
                f"Reload check: {check['dps']:,} DPS, {check['ehp']:,} EHP, passes the rules."
            )
        else:
            out.append(f"Reload check FAILED: {check.get('reason')} ({check.get('dps', 0):,} DPS).")
    out += [
        "",
        "Rules, against the build before the search: EHP >= 90%, no new attribute shortfall, "
        "skill costs still sustained.",
    ]
    top = report["screen_top"][:10]
    if top:
        out += ["", "Strongest supports added to the current set (before the rules):", ""]
        out += [f"- {r['support']}: {r['dps']:,} DPS" for r in top]
    if report["unresolved"]:
        out += ["", f"PoB could not resolve: {', '.join(report['unresolved'])}."]
    if report.get("restored") is False:
        out += ["", f"Warning: the original build was not reloaded: {report.get('restore_error')}"]
    return "\n".join(out)
