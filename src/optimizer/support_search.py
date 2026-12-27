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

PoB does not model every limit on using a skill, so these supports are never added
(only kept when the build already uses them): supports that make the skill unusable
until a condition is met or give it a cooldown (USAGE_LIMITS), lineage supports another
skill already uses, and untiered supports no player has been seen with.

Every candidate must pass the gear search's validity rules against the build
as it was before the search (gear_upgrade.reject_reason): EHP >= 90%, no new
attribute or Spirit shortfall, skill costs still sustained.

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
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from ..calculator.v2_spell_db import trigger_note
    from ..gem_wording import support_effect_lines
    from ..pob import assumed_ailments, lost_sources
    from ..pob.open_build import KeptBuild
    from .gear_upgrade import (
        MAX_CONSECUTIVE_ERRORS,
        OUTPUT_KEYS,
        PER_HIT_NOTE,
        GearSearchError,
        MeasureFailure,
        SkillMeasurer,
        minion_dps_note,
        per_second,
        quest_spirit,
        reject_reason,
    )
    from .support_validation import SupportRuleData, load_rule_data, support_applies
except ImportError:  # pragma: no cover - direct execution fallback
    from src.calculator.v2_spell_db import trigger_note  # type: ignore
    from src.gem_wording import support_effect_lines  # type: ignore
    from src.optimizer.gear_upgrade import (  # type: ignore
        MAX_CONSECUTIVE_ERRORS,
        OUTPUT_KEYS,
        PER_HIT_NOTE,
        GearSearchError,
        MeasureFailure,
        SkillMeasurer,
        minion_dps_note,
        per_second,
        quest_spirit,
        reject_reason,
    )
    from src.optimizer.support_validation import (  # type: ignore
        SupportRuleData,
        load_rule_data,
        support_applies,
    )
    from src.pob import assumed_ailments, lost_sources  # type: ignore
    from src.pob.open_build import KeptBuild  # type: ignore

logger = logging.getLogger(__name__)

MAX_SUPPORTS = 5  # support sockets of a fully socketed skill gem
POOL_SIZE = 20  # supports kept after the single-support screen
MAX_PASSES = 3
# A lost source matters when the set keeps less than this part of its DPS without the state.
SOURCE_MATTERS = 0.99
MIN_GAIN = 0.002  # a descent step must beat the best so far by 0.2%

# Support stats that stop the skill from being used freely -> what it takes ({v} = value,
# {s} = value in seconds). PoB counts the bonus but not the limit; for the cooldown it
# lowers the hit rate but not damage over time.
USAGE_LIMITS = {
    "active_skill_requires_X_glory": "every use needs {v} Glory",
    "support_combo_finisher_required_number_of_combo_stacks": "every use needs {v} Combo",
    "skill_unusable_until_moved_X_distance": "you must move before every use",
    "skill_cannot_be_used_unless_stationary_for_X_ms": "you must stand still for {s} s",
    "support_hourglass_display_cooldown_time_ms": "gives the skill a {s} s cooldown",
}
# Costs PoB assumes the build can always pay. Searched, but named in the report.
USE_COSTS = {
    "support_rageforged_consumes_X_rage_to_enrage_skill_use": "spends {v} Rage per use",
    "support_minion_pact_user_life_%_removed_from_nearby_minion": "drains a minion's life per use",
    "consume_%_of_maximum_mana_flask_charges_on_skill_use": "spends {v}% of Mana Flask charges per use",
    "consume_%_of_maximum_life_flask_charges_on_skill_use": "spends {v}% of Life Flask charges per use",
    "skill_consume_frenzy_charge_to_gain_skill_speed_+%_final": "spends a Frenzy Charge per use",
    "skill_consume_power_charge_to_gain_critical_strike_chance_+%_final": "spends a Power Charge per use",
    "skill_consume_up_to_X_corpses_on_use": "needs a corpse per use",
    "sacrifice_%_life_on_skill_use": "sacrifices {v}% of your Life per use",
    "support_concentrated_effect_skill_area_of_effect_+%_final": "changes area of effect by {v}%",
    "support_active_skill_consume_enemy_freeze_to_gain_damage_+%_final": "needs a Frozen enemy",
    "support_gem_consume_enemy_fully_broken_armour_to_gain_damage_+%_final": "needs Fully Broken Armour",
}
# Bonuses that only count in some situations -> when. Whether PoB counts one depends on the
# build's config, so a recommended support names its condition.
CONDITIONS = {
    "support_executioner_damage_vs_enemies_on_low_life_+%_final": "against enemies on Low Life",
    "support_executioner_damage_+%_final_while_on_low_life": "while you are on Low Life",
    "support_attack_damage_spirit_cost_attack_damage_+%_on_low_life": "while you are on Low Life",
    "support_spell_damage_+%_final_while_above_90%_maximum_mana": "while above 90% Mana",
    "support_close_combat_attack_damage_+%_final_from_distance": "close to the enemy",
    "support_far_combat_attack_damage_+%_final_from_distance": "far from the enemy",
    "non_skill_base_all_damage_%_to_gain_as_fire_with_attacks_vs_burning_enemies": (
        "against Burning enemies"
    ),
    "support_morrigans_refuge_damage_+%_final_vs_frozen_enemies": "against Frozen enemies",
    "support_voranas_siege_hit_damage_+%_final_vs_isolated_enemies": "against a lone enemy",
    "support_melee_damage_+%_final_vs_higher_percent_life_target": (
        "while the enemy has a higher percentage of Life than you"
    ),
    "support_chaotic_assassination_damage_over_time_+%_final_against_full_life_enemies": (
        "against enemies on full Life"
    ),
    "support_chaos_damage_+%_final_if_corpse_consumed_on_use": "when the use consumes a corpse",
    "support_chaos_damage_+%_final_per_corpse_consumed_on_use": "when the use consumes corpses",
    "support_culmination_damage_+%_final_per_combo_stack": "with Combo built up",
    "support_called_shots_projectile_damage_+%_final_when_matching_direction": (
        "when the shot matches the marked direction"
    ),
    "support_max_attack_damage_+%_final_if_current_poise_is_nonzero": (
        "while your Heavy Stun bar is not empty"
    ),
    "support_no_fear_damage_+%_final_per_second_up_to_30%": "after standing still for a while",
    "support_chanelling_damage_+%_final_per_second_channelling": "after channelling for a while",
    "support_charge_inhibitor_damage_+%_final_if_you_have_charge": "while you have a Charge",
    "support_infusion_inhibitor_damage_+%_final_if_you_have_infusion": (
        "while you have an Infusion"
    ),
    "support_uhtreds_chalice_damage_+%_final_if_used_life_flask_in_past_8_seconds": (
        "for 8 s after using a Life Flask"
    ),
    "support_crazed_minions_minion_damage_+%_final_if_revived_recently": (
        "for minions revived recently"
    ),
    "support_retreating_assault_projectile_damage_+%_final_if_melee_hit_in_past_8_seconds": (
        "for 8 s after a melee hit"
    ),
    "support_retreating_assault_projectile_damage_+%_final_if_melee_hit_in_past_4_seconds": (
        "for 4 s after a melee hit"
    ),
    "support_advancing_assault_melee_damage_+%_final_if_projectile_attack_damage_hit_in_past_8_seconds": (
        "for 8 s after a projectile hit"
    ),
    "support_advancing_assault_melee_damage_+%_final_if_projectile_attack_damage_hit_in_past_4_seconds": (
        "for 4 s after a projectile hit"
    ),
}
# More totems, storms, minions... at once. PoB's DPS is mostly for one of them.
LIMIT_RAISES = {
    "base_limit_+": "+{v} to the skill's Limit",
    "support_storm_skill_limit_+": "+{v} to the skill's Limit",
}
# Supports without a tier are mostly leftovers from older versions; the game data has no
# "obtainable" flag. These are the only ones worn in 80 real 1.0 builds (2,448 supports).
UNTIERED_IN_USE = {"Elemental Penetration", "Bhatair's Vengeance", "Scouring Flame"}


# What a support takes away. PoB's DPS follows most of these, but not what the build loses.
DRAWBACK = re.compile(r"\bcannot\b|\bdeal no\b|\bcan only\b|reflected back to you", re.I)


BLOCKS_AILMENTS = re.compile(r"cannot inflict (elemental ailments|freeze, shock or ignite)", re.I)
# From this share of the DPS on, a support that blocks ailments costs more than its own
# bonus (Elemental Focus: 25% more damage) brings back.
AILMENTS_MATTER = 0.2


def _stat_notes(effects: Dict[str, Any], texts: Dict[str, str]) -> Tuple[str, ...]:
    return tuple(
        text.format(v=effects[stat], s=f"{float(effects[stat]) / 1000:g}")
        for stat, text in texts.items()
        if effects.get(stat)
    )


@dataclass(frozen=True)
class Support:
    name: str
    level: int
    family: Tuple[str, ...]
    grants: bool
    lineage: bool = False
    untiered: bool = False
    limits: Tuple[str, ...] = field(default=(), compare=False)
    costs: Tuple[str, ...] = field(default=(), compare=False)
    conditions: Tuple[str, ...] = field(default=(), compare=False)
    raises_limit: Tuple[str, ...] = field(default=(), compare=False)
    drawbacks: Tuple[str, ...] = field(default=(), compare=False)

    @property
    def blocks_ailments(self) -> bool:
        return any(BLOCKS_AILMENTS.search(line) for line in self.drawbacks)

    def gem(self) -> Dict[str, Any]:
        return {"name": self.name, "level": self.level, "quality": 0}


def _support(record: Dict[str, Any]) -> Optional[Support]:
    name = record.get("gem_name") or record.get("name")
    if not name or "[DNT" in name or "Coming Soon" in name:
        return None
    lineage = "lineage" in (record.get("gem_tags") or [])
    effects = record.get("effects") or {}
    return Support(
        name=name,
        # Every support gem is level 1 in game (skill_gems natural_max_level). A record's
        # max_level counts data rows, which gave "Chaos Attunement (level 40)".
        level=1,
        family=tuple(record.get("gem_family") or [name]),
        grants=bool(record.get("grants_skills")),
        lineage=lineage,
        untiered=record.get("tier") == 0 and not lineage and name not in UNTIERED_IN_USE,
        limits=_stat_notes(effects, USAGE_LIMITS),
        costs=_stat_notes(effects, USE_COSTS),
        conditions=_stat_notes(effects, CONDITIONS),
        raises_limit=_stat_notes(effects, LIMIT_RAISES),
        drawbacks=tuple(line for line in support_effect_lines(record)[0] if DRAWBACK.search(line)),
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
        out = per_second({k: (out.get(k) or 0) for k in OUTPUT_KEYS})
        return out, reject_reason(out, self.base_out)


def _dps(out: Dict[str, Any]) -> float:
    return float(out.get("CombinedDPS") or 0)


def _keep_limit_supports(
    scorer: SupportScorer, current: List[Support], cur_dps: float
) -> List[Support]:
    """Current supports that raise a Limit without PoB counting it: moved to ``locked``.

    PoB's DPS is mostly for one totem, storm or minion, so without this the search would
    trade a second totem for a few percent. Where PoB does count the Limit (Doedre's
    Undoing: more cursed areas, more toads), taking the support out costs DPS and it is
    compared like any other.
    """
    kept = []
    for sup in [s for s in current if s.raises_limit]:
        out, _ = scorer.score([s for s in current if s is not sup])
        if _dps(out) >= cur_dps * (1 - MIN_GAIN):
            kept.append(sup)
    for sup in kept:
        current.remove(sup)
        scorer.locked.append(sup)
    return kept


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
    """One support per Category (family) in a skill; some gems are in two of them."""
    return any(s and i != slot and set(s.family) & set(cand.family) for i, s in enumerate(chosen))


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


BEST_SET = "Best supports"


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


def _lineage_elsewhere(client: Any, group: int, known: Dict[str, Support]) -> set:
    """Lineage supports in the build's other enabled skills: one copy across all skills."""
    names = set()
    for g in (client.get_skills() or {}).get("skillGroups") or []:
        if int(g.get("index") or 0) == group or g.get("enabled") is False:
            continue
        for gem in g.get("gems") or []:
            sup = known.get(gem.get("name") or "")
            if sup and sup.lineage and gem.get("enabled", True):
                names.add(sup.name)
    return names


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


def _keep_sources(
    scorer: SupportScorer,
    m: SkillMeasurer,
    src: str,
    current: List[Support],
    pool: List[Support],
    slots: int,
    max_passes: int,
    best_dps: float,
    best_set: List[Support],
) -> Dict[str, Any]:
    """The found set, checked for a support that creates a state PoB counts either way.

    With Withering Touch gone PoB still counts the build's Withered stacks. So the set is
    measured without them, and a second search keeps the support. The better of the two
    honest numbers wins ("prefer_keeping"). {} when no such support is lost.
    """
    if not best_set or not any(
        lost_sources.created_by_support(s.name) for s in current if s not in best_set
    ):
        return {}
    scorer.score(best_set)
    after = (scorer.client.get_build("xml") or {}).get("xml") or ""
    gone = lost_sources.lost(src, after)
    if not gone:
        return {}
    real = _dps(m.measure(lost_sources.without(after, gone)))
    m.measure(src)  # the scorer works on the build as the player has it
    if real >= best_dps * SOURCE_MATTERS:
        return {}
    keep = [s for s in current if lost_sources.created_by_support(s.name) & set(gone)]
    scorer.locked.extend(keep)
    try:
        rest = [s for s in pool if s not in keep and not _clashes(s, keep)]
        # The found set is a good start, so one short search is enough.
        start = [s for s in best_set if s in rest]
        dps, others, out = descend(scorer, rest, start, slots - len(keep), max_passes)
    finally:
        del scorer.locked[-len(keep) :]
    return {
        "lost": gone,
        "real_dps": round(real),
        "raw": (best_dps, best_set, {}),
        "kept": (dps, keep + others, out),
        "prefer_keeping": dps > real,
    }


def _clashes(cand: Support, chosen: List[Support]) -> bool:
    return any(set(s.family) & set(cand.family) for s in chosen)


def _set_summary(found: Optional[Tuple[float, List[Support], Dict]]) -> Dict[str, Any]:
    if not found or not found[1]:
        return {}
    return {"dps": round(found[0]), "supports": [s.name for s in found[1]]}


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
    with KeptBuild(client, original_xml if restore else None, original_name) as open_build:
        m.measure(src)  # first load of a build can differ slightly from later reloads
        ailment_share = assumed_ailments.elemental_share(m.measure, src)
        base_out = m.measure(src)
        if not _dps(base_out):
            raise GearSearchError("The build's main skill shows no DPS in PoB")
        base_out["QuestSpirit"] = quest_spirit(src)
        whose_dps = minion_dps_note(client)
        group, skill = int(m.group or 1), str(m.skill)
        current, locked, others = _live_supports(client, group, known)
        slots = max(len(current), max_supports - len(locked))
        pool, types_known = support_pool(rules, skill)
        scorer = SupportScorer(client, group, skill, locked, base_out)

        cur_out, cur_why = scorer.score(current)
        worn = list(current)
        kept_limit = _keep_limit_supports(scorer, current, _dps(cur_out))
        slots -= len(kept_limit)
        used = _lineage_elsewhere(client, group, known)
        others_pool = [s for s in pool if s not in worn]
        untiered = [s for s in others_pool if s.untiered]
        limited = [s for s in others_pool if s.limits and not s.untiered and s.name not in used]
        taken = [s for s in others_pool if s.name in used]
        # PoB keeps counting the enemy as chilled when a support stops the skill from chilling.
        blocking = [
            s
            for s in others_pool
            if s.blocks_ailments and ailment_share >= AILMENTS_MATTER and s not in untiered
        ]
        left_out = set(untiered + limited + taken + blocking)
        kept, rows = screen(
            scorer, [s for s in others_pool if s not in left_out], current, pool_size
        )
        search_pool = list(dict.fromkeys(current + kept))
        runs = [descend(scorer, search_pool, current, slots, max_passes)]
        runs.append(descend(scorer, search_pool, [], slots, max_passes))
        best_dps, best_set, best_out = max(runs, key=lambda r: r[0])

        cur_dps = _dps(cur_out) if not cur_why else 0.0
        source = _keep_sources(
            scorer, m, src, current, search_pool, slots, max_passes, best_dps, best_set
        )
        if source.get("prefer_keeping"):
            best_dps, best_set, best_out = source["kept"]
        improved = best_dps > cur_dps * (1 + MIN_GAIN)
        check: Dict[str, Any] = {}
        edited: Dict[str, str] = {}
        if improved:
            scorer.score(best_set)
            best_xml = (client.get_build("xml") or {}).get("xml")
            check = _verify(client, m, base_out)
            if best_xml:
                edited[BEST_SET] = best_xml
        ailments = assumed_ailments.compare(m.measure, src, edited)
        report = {
            "skill": skill,
            "group": group,
            "minion_note": whose_dps,
            "base": {"dps": round(_dps(base_out)), "ehp": round(base_out.get("TotalEHP") or 0)},
            "locked": [s.name for s in locked],
            "other_gems": others,
            "kept_limit": {s.name: list(s.raises_limit) for s in kept_limit},
            "slots": slots,
            "current": {
                "supports": [s.name for s in worn],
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
            "ailments": ailments,
            "source": {
                **{k: source[k] for k in ("lost", "real_dps", "prefer_keeping") if k in source},
                "raw": _set_summary(source.get("raw")),
                "kept": _set_summary(source.get("kept")),
            },
            "types_known": types_known,
            "per_hit_in_pob": bool(base_out.get("PerHitInPoB")),
            "costs": {s.name: list(s.limits + s.costs) for s in best_set if s.limits or s.costs},
            "conditions": {s.name: list(s.conditions) for s in best_set if s.conditions},
            "drawbacks": {
                s.name: list(s.drawbacks) for s in best_set if s.drawbacks and s not in worn
            },
            "dropped": [s.name for s in current if s not in best_set],
            "left_out": {
                "limited": {s.name: list(s.limits) for s in limited},
                "used_elsewhere": sorted(s.name for s in taken),
                "untiered": len(untiered),
                "blocking": sorted(s.name for s in blocking),
                "ailment_share": round(ailment_share * 100),
            },
            "pool": len(pool),
            "screen_top": [
                {"support": r["support"].name, "dps": round(r["dps"])}
                for r in sorted(rows, key=lambda r: -r["dps"])
                if r["dps"]
            ][:pool_size],
            "unresolved": sorted(scorer.unresolved),
            "evaluations": scorer.evals,
        }
    report.update(open_build.result)
    report["loads"] = m.loads
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


def _gain(new: float, old: float) -> str:
    return f"{(new / old - 1) * 100:+.1f}%" if old else "n/a"


def _format_source(report: Dict[str, Any], reference: int) -> List[str]:
    """What the set is worth when the support that creates a counted state is gone."""
    found = report.get("source") or {}
    if not found.get("lost"):
        return []
    what = lost_sources.describe(found["lost"])
    raw, kept = found["raw"], found["kept"]
    honest = f"{found['real_dps']:,} DPS ({_gain(found['real_dps'], reference)})"
    why = (
        f"The only thing I found in the build that creates a state PoB counts: {what}. "
        "PoB keeps counting that state when the support is gone."
    )
    if found["prefer_keeping"]:
        return [
            "",
            f"**Kept: {what}.** {why}",
            f"PoB shows more for {', '.join(raw['supports'])}: {raw['dps']:,} DPS, but only "
            f"{honest} without that state. Use that set only if something else, such as an ally, "
            "keeps the state up.",
        ]
    out = [
        "",
        f"**This set removes {what}.** {why} Without that state the set has {honest}: use this "
        "number.",
    ]
    if kept:
        out.append(
            f"Best set that keeps it: {', '.join(kept['supports'])}: {kept['dps']:,} DPS "
            f"({_gain(kept['dps'], reference)})."
        )
    return out


def format_support_report(report: Dict[str, Any]) -> str:
    """Markdown summary of a find_best_supports() result."""
    base, cur, best = report["base"], report["current"], report["best"]
    out = [
        f"# Support search: {report['skill']}",
        "",
        f"Current build: {base['dps']:,} DPS, {base['ehp']:,} EHP. Socket group "
        f"{report['group']}, {report['slots']} support slots searched.",
    ]
    if trigger_note(report["skill"]):
        out.append(trigger_note(report["skill"]))
    if report.get("minion_note"):
        out.append(report["minion_note"])
    if report["per_hit_in_pob"]:
        out.append(PER_HIT_NOTE)
    if report["locked"]:
        out.append(f"Kept in place (they grant the skill): {', '.join(report['locked'])}.")
    if report["kept_limit"]:
        raised = "; ".join(f"{n}: {', '.join(why)}" for n, why in report["kept_limit"].items())
        out.append(
            f"Kept in place, because PoB's DPS leaves out what they do ({raised}). More of them "
            "active at once is real damage that this search cannot measure."
        )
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
    names = ", ".join(
        [f"{s['name']} (level {s['level']})" for s in best["supports"]]
        + [f"{name} (kept)" for name in report["kept_limit"]]
    )
    if not report["improved"]:
        out += ["", "No valid support set beats the current one by more than 0.2%."]
        out += _format_source(report, cur["dps"] or base["dps"])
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
        out += _format_source(report, cur["dps"] or base["dps"])
        if report["costs"]:
            out += ["", "PoB counts these as always active; check that the build can keep it up:"]
            out += [f"- {name}: {', '.join(notes)}" for name, notes in report["costs"].items()]
        if report["conditions"]:
            out += ["", "Bonuses that need a situation (PoB follows the build's config):"]
            out += [
                f"- {name}: only {' or '.join(when)}" for name, when in report["conditions"].items()
            ]
        blockers = [
            name
            for name, what in (report.get("drawbacks") or {}).items()
            if any(BLOCKS_AILMENTS.search(line) for line in what)
        ]
        real = ((report.get("ailments") or {}).get("edited_dps") or {}).get(BEST_SET)
        if blockers and real and real < best["dps"] * 0.99:
            out.append(
                f"{', '.join(blockers)} stops the skill from inflicting elemental ailments, but "
                f"PoB still counts them. Without any ailment this set has {real:,} DPS."
            )
        if report.get("drawbacks"):
            out += ["", "What the new supports take away:"]
            out += [f"- {name}: {'; '.join(what)}" for name, what in report["drawbacks"].items()]
        if report["dropped"]:
            out += [
                "",
                f"Replaced: {', '.join(report['dropped'])}. DPS does not count what a support "
                "does for area, chaining, cost or safety.",
            ]
    reference = cur["dps"] or base["dps"]
    out += assumed_ailments.format_comparison(
        report.get("ailments") or {},
        base["dps"],
        {BEST_SET: (best["dps"] / reference - 1) * 100 if reference else None},
    )
    out += [
        "",
        "Rules, against the build before the search: EHP >= 90%, no new attribute or Spirit shortfall, "
        "skill costs still sustained.",
    ]
    top = report["screen_top"][:10]
    if top:
        out += ["", "Strongest supports added to the current set (before the rules):", ""]
        out += [f"- {r['support']}: {r['dps']:,} DPS" for r in top]
    left = report["left_out"]
    if left["limited"]:
        out += ["", "Not tried, because they limit how often the skill can be used:", ""]
        out += [f"- {name}: {', '.join(why)}" for name, why in sorted(left["limited"].items())]
    if left["used_elsewhere"]:
        out += [
            "",
            "Not tried, because another skill already uses the one copy allowed: "
            f"{', '.join(left['used_elsewhere'])}.",
        ]
    if left.get("blocking"):
        out += [
            "",
            f"Not tried, because {left['ailment_share']}% of the DPS needs the elemental ailments "
            "on the enemy and these stop the skill from inflicting them (PoB would still count "
            f"them): {', '.join(left['blocking'])}.",
        ]
    if left["untiered"]:
        out += [
            "",
            f"Not tried: {left['untiered']} supports without a tier in the game data, which "
            "players probably cannot get.",
        ]
    if report["unresolved"]:
        out += ["", f"PoB could not resolve: {', '.join(report['unresolved'])}."]
    if report.get("restored") is False:
        out += ["", f"Warning: the original build was not reloaded: {report.get('restore_error')}"]
    return "\n".join(out)
