"""
Gem extractor v3 — PoE2 1.0, pure .datc64 (2026-12-12).

Replaces the stub scripts/extract_support_gem_effects.py output (names
guessed from effect ids, effects always {}) with a joined, game-file-only
view, and overlays .datc64 per-level values onto the PoB-sourced
skill_gems.json.

Data flow:
    data/extracted/Data/balance/*.datc64
        -> src/parsers/specifications/skill_gems_spec.py   (gem item join)
        -> src/parsers/specifications/granted_effects_spec.py (GEPL costs,
           spirit, cost multiplier)
        -> data/game/support_gems/support_gems.json + metadata.json
        -> data/game/skill_gems/skill_gems.json  (overlay: per-level
           level_requirement / cost / costs / spirit_reservation_flat
           replaced with .datc64 values; PoB stays the source for the rest)
        -> reconciliation report vs the PoB oracle (skill_gems_v2.json,
           which is NOT overlaid so it stays a pure oracle snapshot)

Run order for a patch refresh:
    1. POB_REPO=<oracle> POB_REF=HEAD python scripts/extract_skill_gems_v2.py
    2. python scripts/extract_skill_gems_rich.py --pob-clone <oracle>
    3. python scripts/extract_gems_datc64_v3.py [--report <path>]
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.specifications.granted_effects_spec import load_granted_effects  # noqa: E402
from src.parsers.specifications.skill_gems_spec import load_skill_gem_tables  # noqa: E402

EXTRACTED = PROJECT_ROOT / "data" / "extracted"
SKILL_GEMS_DIR = PROJECT_ROOT / "data" / "game" / "skill_gems"
SUPPORT_GEMS_DIR = PROJECT_ROOT / "data" / "game" / "support_gems"
UNIQUES_JSON = PROJECT_ROOT / "data" / "game" / "uniques" / "uniques.json"

PATCH = {
    "patch_version": "1.0",
    "patch_name": "1.0 Full Release",
    "patch_released": "2026-12-11",
}

UNRELEASED_RE = re.compile(r"^\[(DNT|UNUSED)", re.IGNORECASE)


def clean_tag(name: str) -> str:
    """'[AoESkill|AoE]' -> 'AoE', '[Fire]' -> 'Fire'."""
    m = re.fullmatch(r"\[([^\]|]*)(?:\|([^\]]*))?\]", name.strip())
    if not m:
        return name.strip()
    return (m.group(2) or m.group(1)).strip()


def level_req_at(reqs: Dict[int, int], level: int) -> int:
    """PoB parity: past the progression table, the requirement holds."""
    if level in reqs:
        return reqs[level]
    below = [lv for lv in reqs if lv <= level]
    return reqs[max(below)] if below else 0


# ----------------------------------------------------------------------------
# Build
# ----------------------------------------------------------------------------


def build_support_gems(gems, sgt, get, skill_effects=None) -> Dict[str, Dict[str, Any]]:
    """Support gems keyed by granted-effect id (the pre-1.0 key scheme)."""
    ge_rows = sgt._rows("grantedeffects")
    ge_index = {r["id"]: i for i, r in enumerate(ge_rows)}
    skill_types = [r["id"] for r in sgt._rows("activeskilltype")]
    stats = [r["id"] for r in sgt._rows("stats")]
    stat_sets = sgt._rows("grantedeffectstatsets")
    families = sgt._rows("supportgemfamily")
    # supportgems.SkillGem -> family names
    family_by_skillgem: Dict[int, List[str]] = {}
    for r in sgt._rows("supportgems"):
        if r["skill_gem"] is not None:
            family_by_skillgem[r["skill_gem"]] = [
                families[f]["id"] for f in r["family"] if f < len(families)
            ]
    # level-1 additional stats per stat set
    lvl1_stats: Dict[int, dict] = {}
    for r in sgt._rows("grantedeffectstatsetsperlevel"):
        if r["stat_set"] is None or r["gem_level"] != 1 or r["stat_set"] in lvl1_stats:
            continue
        lvl1_stats[r["stat_set"]] = r

    per_level = get.per_level_rows()
    out: Dict[str, Dict[str, Any]] = {}
    for g in gems:
        if not g.is_support or UNRELEASED_RE.match(g.name or "") or not g.name:
            continue
        eff = g.effects[0] if g.effects else None
        if not eff or not eff["granted_effect_id"]:
            continue
        ge_id = eff["granted_effect_id"]
        if ge_id in out:
            continue
        ge_row = ge_index[ge_id]
        ge = ge_rows[ge_row]
        levels = per_level.get(ge_row, {})
        lv1 = levels.get(1) or (levels[min(levels)] if levels else {})

        effects: Dict[str, Any] = {}
        ss_idx = ge["stat_set"]
        if ss_idx is not None and ss_idx < len(stat_sets):
            ss = stat_sets[ss_idx]
            for k, v in zip(ss["constant_stats"], ss["constant_stat_values"]):
                if k < len(stats):
                    effects[stats[k]] = v
            pl = lvl1_stats.get(ss_idx)
            if pl:
                for k, v in zip(pl["additional_stats"], pl["additional_stat_values"]):
                    if k < len(stats):
                        effects[stats[k]] = v
                for k in pl["additional_boolean_stats"]:
                    if k < len(stats):
                        effects[stats[k]] = True

        def types(keys):
            return [skill_types[k] for k in keys if k < len(skill_types)]

        cost_mult = lv1.get("cost_multiplier", 100) if lv1 else 100
        spirit = lv1.get("spirit_reservation", 0) if lv1 else 0
        tag_names = [clean_tag(t) for t in eff["tag_names"]]
        display = g.name
        out[ge_id] = {
            "row_index": ge_row,
            "id": ge_id,
            "name": display if display.endswith("Support") else f"{display} Support",
            "gem_name": display,
            "base_item_id": g.base_item_id,
            "is_support": True,
            "tier": g.tier,
            "tags": [t.lower() for t in tag_names],
            "gem_tags": eff["tags"],
            "requirements": {"level": level_req_at(g.level_requirements, 1), **g.requirements},
            "spirit_cost": spirit or 0,
            "spirit_gem": eff["spirit_gem"],
            # In-game "Cost Multiplier" (100 = none). Formatter prints it as %.
            "cost_multiplier": cost_mult if cost_mult != 100 else None,
            "reservation_multiplier": (
                lv1.get("reservation_multiplier")
                if lv1 and lv1.get("reservation_multiplier") != 100
                else None
            ),
            "max_level": max(levels) if levels else 0,
            "gem_family": family_by_skillgem.get(g.skillgem_row, []),
            "require_skill_types": types(ge["support_types"]),
            "add_skill_types": types(ge["add_types"]),
            "exclude_skill_types": types(ge["exclude_types"]),
            # Back-compat: the formatter prints compatible_with. Derived from
            # the real SupportTypes list (was a hardcoded ['spell','attack']).
            "compatible_with": [
                t for t in types(ge["support_types"]) if t not in ("AND", "OR", "NOT")
            ],
            "effects": effects,
            # Skills this support grants (GemEffects.AdditionalGrantedEffects),
            # e.g. Doedre's Undoing -> Dark Consequences.
            "grants_skills": [
                {"effect_id": a, "name": (skill_effects or {}).get(a, {}).get("name") or a}
                for a in eff["additional_granted_effect_ids"]
                if not (skill_effects or {}).get(a, {}).get("is_support")
            ],
        }
    return out


def reconcile(gems, get, v2_skills: dict, v1_gems: list) -> Dict[str, Any]:
    """Compare .datc64 values to the PoB 1.0 oracle, per gem and per level."""
    typed = get.typed_costs_by_effect_id()
    spirit = get.spirit_by_effect_id()
    by_effect = {}
    for g in gems:
        for e in g.effects:
            if e["granted_effect_id"]:
                by_effect.setdefault(e["granted_effect_id"], g)

    pob_req = {}
    for rec in v1_gems:
        ge = rec.get("granted_effect") or {}
        if ge.get("effect_id"):
            pob_req[ge["effect_id"]] = rec

    stats = {
        k: {"gems": 0, "gem_match": 0, "levels": 0, "level_match": 0}
        for k in ("cost", "spirit", "level_req", "attributes")
    }
    mismatches: Dict[str, List[dict]] = {k: [] for k in stats}

    for rec in v1_gems:
        ge_id = (rec.get("granted_effect") or {}).get("effect_id")
        g = by_effect.get(ge_id)
        v2 = v2_skills.get(ge_id)
        if g is None or not isinstance(v2, dict):
            continue
        levels = [lv for lv in (v2.get("levels") or []) if isinstance(lv, dict)]

        # --- cost (all resource types) ---
        pob_costs = {n + 1: lv["cost"] for n, lv in enumerate(levels) if lv.get("cost")}
        if pob_costs:
            stats["cost"]["gems"] += 1
            bad = []
            for lvl, pc in pob_costs.items():
                stats["cost"]["levels"] += 1
                dc = typed.get(ge_id, {}).get(lvl, {})
                if dc == pc:
                    stats["cost"]["level_match"] += 1
                else:
                    bad.append((lvl, pc, dc))
            if not bad:
                stats["cost"]["gem_match"] += 1
            else:
                mismatches["cost"].append(
                    {"gem": rec["name"], "effect": ge_id, "first": bad[0], "n_levels": len(bad)}
                )

        # --- spirit ---
        pob_sp = {
            n + 1: lv["spiritReservationFlat"]
            for n, lv in enumerate(levels)
            if "spiritReservationFlat" in lv
        }
        dsp = spirit.get(ge_id, {})
        if pob_sp or dsp:
            stats["spirit"]["gems"] += 1
            bad = []
            for lvl in sorted(set(pob_sp) | set(dsp)):
                if lvl > len(levels):
                    continue
                stats["spirit"]["levels"] += 1
                if pob_sp.get(lvl) == dsp.get(lvl):
                    stats["spirit"]["level_match"] += 1
                else:
                    bad.append((lvl, pob_sp.get(lvl), dsp.get(lvl)))
            if not bad:
                stats["spirit"]["gem_match"] += 1
            else:
                mismatches["spirit"].append(
                    {"gem": rec["name"], "effect": ge_id, "first": bad[0], "n_levels": len(bad)}
                )

        # --- level requirement ---
        stats["level_req"]["gems"] += 1
        bad = []
        for n, lv in enumerate(levels):
            if "levelRequirement" not in lv:
                continue
            stats["level_req"]["levels"] += 1
            d = level_req_at(g.level_requirements, n + 1)
            if int(lv["levelRequirement"]) == d:
                stats["level_req"]["level_match"] += 1
            else:
                bad.append((n + 1, lv["levelRequirement"], d))
        if not bad:
            stats["level_req"]["gem_match"] += 1
        else:
            mismatches["level_req"].append(
                {"gem": rec["name"], "effect": ge_id, "first": bad[0], "n_levels": len(bad)}
            )

        # --- attribute requirements ---
        r = rec.get("requirements") or {}
        stats["attributes"]["gems"] += 1
        pob_attr = {k: int(r.get(k, 0) or 0) for k in ("str", "dex", "int")}
        if pob_attr == g.requirements:
            stats["attributes"]["gem_match"] += 1
        else:
            mismatches["attributes"].append(
                {"gem": rec["name"], "effect": ge_id, "pob": pob_attr, "datc64": g.requirements}
            )

    for v in stats.values():
        v["gem_pct"] = round(100.0 * v["gem_match"] / v["gems"], 2) if v["gems"] else None
        v["level_pct"] = round(100.0 * v["level_match"] / v["levels"], 2) if v["levels"] else None
    return {"summary": stats, "mismatches": mismatches}


def reconcile_damage(damage: Dict[str, Dict[int, dict]], v2_skills: dict) -> Dict[str, Any]:
    """Compare .datc64 base damage and crit to the PoB oracle, per effect and level.

    PoB keeps some minion/monster damage as the float multiplier it resolves
    by monster level at runtime (e.g. 0.1 / 1.9); those count as
    "pob_multiplier_form", not mismatches.
    """
    out = {"damage": collections.Counter(), "crit": collections.Counter()}
    mismatches: List[tuple] = []
    for eid, levels in damage.items():
        rec = v2_skills.get(eid)
        if not isinstance(rec, dict) or not rec.get("statSets"):
            continue
        ss = rec["statSets"][0]
        names = ss.get("stats") or []
        pob_levels = ss.get("levels") or []
        rec_levels = rec.get("levels") or []
        for lvl, game in levels.items():
            pl = (
                pob_levels.get(str(lvl))
                if isinstance(pob_levels, dict)
                else (pob_levels[lvl - 1] if 0 < lvl <= len(pob_levels) else None)
            )
            if isinstance(pl, dict):
                for i, name in enumerate(names):
                    if name not in game["base_damage"]:
                        continue
                    pv = pl.get(str(i + 1))
                    if not isinstance(pv, (int, float)):
                        continue
                    gv = game["base_damage"][name]
                    if abs(pv - gv) < 1e-6:
                        out["damage"]["match"] += 1
                    elif abs(pv - round(pv)) > 1e-6:
                        out["damage"]["pob_multiplier_form"] += 1
                    else:
                        out["damage"]["mismatch"] += 1
                        mismatches.append((eid, lvl, name, pv, gv))
            rl = (
                rec_levels[lvl - 1]
                if isinstance(rec_levels, list) and 0 < lvl <= len(rec_levels)
                else None
            )
            if (
                isinstance(rl, dict)
                and rl.get("critChance") is not None
                and game["crit_chance"] is not None
            ):
                ok = abs(float(rl["critChance"]) - game["crit_chance"]) < 1e-6
                out["crit"]["match" if ok else "mismatch"] += 1
    return {"summary": {k: dict(v) for k, v in out.items()}, "mismatches": mismatches}


def overlay_skill_gems(
    v1: dict, gems, get, damage: Optional[Dict[str, Dict[int, dict]]] = None
) -> Dict[str, int]:
    """Replace per-level level_requirement / cost / spirit / crit with .datc64
    values, and add per-level base_damage ({stat_id: value}) from the game file."""
    typed = get.typed_costs_by_effect_id()
    spirit = get.spirit_by_effect_id()
    by_effect = {}
    for g in gems:
        for e in g.effects:
            if e["granted_effect_id"]:
                by_effect.setdefault(e["granted_effect_id"], g)
    counts = {"records": 0, "overlaid": 0, "levels_changed": 0}
    for rec in v1["skill_gems"]:
        counts["records"] += 1
        ge = rec.get("granted_effect") or {}
        g = by_effect.get(ge.get("effect_id"))
        if g is None:
            continue
        counts["overlaid"] += 1
        eid = ge["effect_id"]
        for lvl_s, lv in (ge.get("levels") or {}).items():
            lvl = int(lvl_s)
            before = json.dumps(lv, sort_keys=True)
            lv["level_requirement"] = float(level_req_at(g.level_requirements, lvl))
            costs = typed.get(eid, {}).get(lvl)
            if costs:
                first = next(iter(costs.items()))
                lv["cost"] = {"type": first[0], "value": first[1]}
                lv["costs"] = dict(costs)
            else:
                lv.pop("cost", None)
                lv.pop("costs", None)
            sp = spirit.get(eid, {}).get(lvl)
            if sp:
                lv["spirit_reservation_flat"] = sp
            else:
                lv.pop("spirit_reservation_flat", None)
            game = (damage or {}).get(eid, {}).get(lvl)
            if game:
                if game["base_damage"]:
                    lv["base_damage"] = dict(game["base_damage"])
                if game["crit_chance"] is not None:
                    lv["crit_chance"] = game["crit_chance"]
            if json.dumps(lv, sort_keys=True) != before:
                counts["levels_changed"] += 1
        rec["datc64_values"] = True
    return counts


GRANTED_KINDS = ("Attack", "Spell", "Minion", "Buff", "Warcry", "Trap", "Totem")


def granted_kind(skill_types: List[str]) -> str:
    """Coarse kind for a gemless granted skill, from its activeskills types."""
    for kind in GRANTED_KINDS:
        if kind in skill_types:
            return kind
    return "Skill"


def load_unique_names_by_mod(path: Path) -> Dict[str, List[str]]:
    """mod id -> unique item names, from the canonical uniques.json.

    Read-only. Which mods a unique has comes from PoB Export (the client does
    not ship that link; see uniques.json mod_membership_source), so item
    sources resolved through it are labelled per record.
    """
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out: Dict[str, List[str]] = {}
    for u in data.get("uniques", []):
        for mid in u.get("mod_ids") or []:
            if u.get("name") and u["name"] not in out.setdefault(mid, []):
                out[mid].append(u["name"])
    return out


def resolve_sources(srcs: List[dict], unique_by_mod: Dict[str, List[str]]) -> List[dict]:
    """Attach unique item names to item_mod sources (labelled as PoB-sourced)."""
    out = []
    for src in srcs:
        src = dict(src)
        if src["type"] == "item_mod":
            names = unique_by_mod.get(src["mod_id"]) or []
            if names:
                src["uniques"] = names
                src["uniques_source"] = "pob2_export_mod_ids"
        out.append(src)
    return out


def level_entry(effect: dict, lvl: int) -> Dict[str, Any]:
    """Per-level game-file values of one effect, in skill_gems.json level form.

    Set 1 (the primary stat set) supplies base_damage / crit_chance /
    base_multiplier; later stat sets are kept separately under
    stat_set_damage / stat_set_base_multiplier keyed by set index.
    """
    src = effect["levels"].get(lvl) or {}
    out: Dict[str, Any] = {}
    for k in ("cooldown", "attack_speed_multiplier", "attack_time_ms"):
        if k in src:
            out[k] = src[k]
    sets = src.get("sets") or {}
    primary = sets.get(1) or {}
    for k in ("base_damage", "crit_chance", "base_multiplier"):
        if k in primary:
            out[k] = primary[k]
    extra_dmg = {str(n): v["base_damage"] for n, v in sets.items() if n > 1 and "base_damage" in v}
    if extra_dmg:
        out["stat_set_damage"] = extra_dmg
    extra_mult = {
        str(n): v["base_multiplier"] for n, v in sets.items() if n > 1 and "base_multiplier" in v
    }
    if extra_mult:
        out["stat_set_base_multiplier"] = extra_mult
    return out


def game_stat_sets(effect: dict) -> List[dict]:
    return [dict(ss) for ss in effect["stat_sets"]]


SUPPORT_CONTEXT_RE = re.compile(r"<<support_context_(\w+)>>")


def display_name(name: str, srcs: List[dict]) -> str:
    """Fill the runtime placeholders some granted-skill names carry.

    "Living Bolt (<<support_context_spell>>)" -> "Living Bolt (Spell)";
    "Command: {0}" (filled in-game with the minion's name) -> "Command: <gem>"
    when a single gem grants it.
    """
    name = SUPPORT_CONTEXT_RE.sub(lambda m: m.group(1).replace("_", " ").title(), name)
    if "{0}" in name:
        gems = [s["name"] for s in srcs if s["type"] in ("gem", "support") and s.get("name")]
        name = name.replace("{0}", gems[0] if len(gems) == 1 else "<minion>")
    return " ".join(name.split())


def build_granted_skills(
    v1: dict,
    effects: Dict[str, dict],
    sources: Dict[str, List[dict]],
    unique_by_mod: Dict[str, List[str]],
    typed_costs: Dict[str, Dict[int, Dict[str, int]]],
) -> List[Dict[str, Any]]:
    """Gemless granted skills: effects some gem/support/passive/item grants
    that have no record of their own in skill_gems.json (support-granted
    Dark Consequences, Doom Blast, Plague Burst; secondary skills of active
    gems such as minion commands). Pure .datc64.
    """
    have = {(r.get("granted_effect") or {}).get("effect_id") for r in v1["skill_gems"]}
    out = []
    for eid in sorted(sources):
        e = effects.get(eid)
        if eid in have or e is None or e["is_support"]:
            continue
        name = e["name"]
        if not name or UNRELEASED_RE.match(name) or name.startswith("["):
            continue
        levels: Dict[str, Any] = {}
        for lvl in sorted(set(e["levels"]) | set(typed_costs.get(eid, {}))):
            entry = level_entry(e, lvl)
            costs = typed_costs.get(eid, {}).get(lvl)
            if costs:
                first = next(iter(costs.items()))
                entry["cost"] = {"type": first[0], "value": first[1]}
                entry["costs"] = dict(costs)
            levels[str(lvl)] = entry
        srcs = resolve_sources(sources[eid], unique_by_mod)
        out.append(
            {
                "effect_id": eid,
                "name": display_name(name, srcs),
                "gem_type": "Granted",
                "granted_skill_kind": granted_kind(e["skill_types"]),
                "description": e["description"] or None,
                "tags": [t.lower() for t in e["skill_types"]],
                "granted_by": srcs,
                "max_level": max((int(k) for k in levels), default=0),
                "granted_effect": {
                    "effect_id": eid,
                    "active_skill_id": e["active_skill_id"],
                    "skill_types": e["skill_types"],
                    "cast_time": e["cast_time"],
                    "levels": levels,
                    "stat_sets": game_stat_sets(e),
                },
            }
        )
    return out


def overlay_effect_details(
    v1: dict,
    effects: Dict[str, dict],
    sources: Dict[str, List[dict]],
    unique_by_mod: Dict[str, List[str]],
) -> Dict[str, int]:
    """Game-file stat sets, attack multipliers, per-set damage and granted_by
    onto every skill_gems.json record.

    stat_sets is replaced wholesale: the PoB-Lua extractor emitted stray
    {index: N} placeholders (it matched the nested levels table), which hid
    every set after the first (Essence Drain's DoT set).
    """
    counts = {"stat_sets": 0, "levels": 0, "granted_by": 0}
    for rec in v1["skill_gems"]:
        ge = rec.get("granted_effect") or {}
        e = effects.get(ge.get("effect_id"))
        if e is None:
            continue
        ge["stat_sets"] = game_stat_sets(e)
        counts["stat_sets"] += 1
        for lvl_s, lv in (ge.get("levels") or {}).items():
            for k in (
                "attack_speed_multiplier",
                "attack_time_ms",
                "base_multiplier",
                "stat_set_damage",
                "stat_set_base_multiplier",
            ):
                lv.pop(k, None)
            game = level_entry(e, int(lvl_s))
            for k in (
                "attack_speed_multiplier",
                "attack_time_ms",
                "base_multiplier",
                "stat_set_damage",
                "stat_set_base_multiplier",
            ):
                if k in game:
                    lv[k] = game[k]
            counts["levels"] += 1
        rec.pop("granted_by", None)
        if sources.get(ge["effect_id"]):
            rec["granted_by"] = resolve_sources(sources[ge["effect_id"]], unique_by_mod)
            counts["granted_by"] += 1
    return counts


def align_later_sets(game_sets: List[dict], pob_sets: List[dict]) -> Dict[int, int]:
    """PoB stat-set index (2..) -> game stat-set index, matched by label.

    PoB drops the game's "Hidden" sets and can reorder the rest (Perforate:
    game Strikes/Hidden/Hidden/Drill/..., PoB Strikes/Drill/...), so a
    positional comparison pairs the wrong sets. Each game set is used once;
    a PoB set whose label has no game counterpart is left out.
    """
    free = [(ss["index"], ss.get("label")) for ss in game_sets if ss.get("index", 0) > 1]
    out: Dict[int, int] = {}
    for pob_idx, ss in enumerate(pob_sets[1:], start=2):
        label = ss.get("label")
        for j, (gidx, glabel) in enumerate(free):
            if label and glabel == label:
                out[pob_idx] = gidx
                del free[j]
                break
    return out


def reconcile_details(effects: Dict[str, dict], v2_skills: dict) -> Dict[str, Any]:
    """Compare attack base multiplier, attack speed multiplier, cooldown and
    later-stat-set damage / base multiplier against the PoB oracle
    (skill_gems_v2.json). Later sets are paired by label (align_later_sets)."""
    out = {
        k: collections.Counter()
        for k in (
            "base_multiplier",
            "attack_speed",
            "cooldown",
            "set_damage",
            "set_base_multiplier",
        )
    }
    mismatches: List[tuple] = []
    for eid, e in effects.items():
        rec = v2_skills.get(eid)
        if not isinstance(rec, dict) or not isinstance(rec.get("levels"), list):
            continue
        for n, pl in enumerate(rec["levels"], start=1):
            if not isinstance(pl, dict):
                continue
            game = level_entry(e, n)
            for key, pkey, gkey in (
                ("base_multiplier", "baseMultiplier", "base_multiplier"),
                ("attack_speed", "attackSpeedMultiplier", "attack_speed_multiplier"),
                ("cooldown", "cooldown", "cooldown"),
            ):
                pv, gv = pl.get(pkey), game.get(gkey)
                if pv is None and gv is None:
                    continue
                ok = pv is not None and gv is not None and abs(float(pv) - float(gv)) < 1e-6
                out[key]["match" if ok else "mismatch"] += 1
                if not ok:
                    mismatches.append((key, eid, n, pv, gv))
        sets = rec.get("statSets") or []
        aligned = align_later_sets(e["stat_sets"], sets)
        for pob_idx, ss in enumerate(sets[1:], start=2):
            idx = aligned.get(pob_idx)
            if idx is None:
                continue
            names = ss.get("stats") or []
            plevels = ss.get("levels")
            if not isinstance(plevels, list):
                continue
            for n, pl in enumerate(plevels, start=1):
                gset = ((e["levels"].get(n) or {}).get("sets") or {}).get(idx) or {}
                if isinstance(pl, dict):
                    pv, gv = pl.get("baseMultiplier"), gset.get("base_multiplier")
                    if pv is not None or gv is not None:
                        ok = pv is not None and gv is not None and abs(pv - gv) < 1e-6
                        out["set_base_multiplier"]["match" if ok else "mismatch"] += 1
                        if not ok:
                            mismatches.append(("set_base_multiplier", eid, n, pv, gv))
                for stat, gv in (gset.get("base_damage") or {}).items():
                    if stat not in names or not isinstance(pl, dict):
                        continue
                    # PoB concatenates the base set's stats in front of a
                    # later set's own (zeroing the inherited copies), so a
                    # set's own value is the LAST occurrence of the stat.
                    pos = len(names) - names[::-1].index(stat)
                    pv = pl.get(str(pos))
                    if not isinstance(pv, (int, float)):
                        continue
                    if abs(pv - gv) < 1e-6:
                        out["set_damage"]["match"] += 1
                    elif abs(pv - round(pv)) > 1e-6:
                        out["set_damage"]["pob_multiplier_form"] += 1
                    else:
                        out["set_damage"]["mismatch"] += 1
                        mismatches.append(("set_damage", eid, n, pv, gv))
    return {"summary": {k: dict(v) for k, v in out.items()}, "mismatches": mismatches}


def write_json(path: Path, payload: Any) -> tuple:
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")
    raw = text.encode("utf-8")
    return len(raw), hashlib.sha256(raw).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--extracted", type=Path, default=EXTRACTED)
    ap.add_argument("--report", type=Path, default=None, help="write full reconciliation JSON here")
    ap.add_argument("--no-overlay", action="store_true", help="skip the skill_gems.json overlay")
    args = ap.parse_args()

    sgt = load_skill_gem_tables(args.extracted)
    get = load_granted_effects(args.extracted)
    gems = sgt.gems()
    print(f"skillgems rows joined: {len(gems)} ({sum(g.is_support for g in gems)} support)")

    v1_path = SKILL_GEMS_DIR / "skill_gems.json"
    v2_path = SKILL_GEMS_DIR / "skill_gems_v2.json"
    v1 = json.loads(v1_path.read_text(encoding="utf-8"))
    v2 = json.loads(v2_path.read_text(encoding="utf-8"))["skills"]

    # 1. Reconcile BEFORE overlaying (PoB values intact in both files).
    rec = reconcile(gems, get, v2, v1["skill_gems"])
    damage = sgt.base_damage_by_effect_id()
    rec_dmg = reconcile_damage(damage, v2)
    for k, v in rec_dmg["summary"].items():
        print(f"  oracle {k:<10} {v}")
    rec["damage"] = rec_dmg
    effects = sgt.skill_effects()
    sources = sgt.granted_skill_sources()
    unique_by_mod = load_unique_names_by_mod(UNIQUES_JSON)
    rec_det = reconcile_details(effects, v2)
    for k, v in rec_det["summary"].items():
        print(f"  oracle {k:<16} {v}")
    rec["details"] = rec_det
    for k, v in rec["summary"].items():
        print(
            f"  oracle {k:<10} gems {v['gem_match']}/{v['gems']} ({v['gem_pct']}%)  levels {v['level_match']}/{v['levels']} ({v['level_pct']}%)"
        )
    if args.report:
        args.report.write_text(
            json.dumps(rec, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        print(f"  report -> {args.report}")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 2. Support gems (pure .datc64).
    supports = build_support_gems(gems, sgt, get, effects)
    SUPPORT_GEMS_DIR.mkdir(parents=True, exist_ok=True)
    n_bytes, sha = write_json(
        SUPPORT_GEMS_DIR / "support_gems.json",
        {
            "metadata": {
                "source": "Fresh extraction from game .datc64 files",
                "extraction_date": now[:10],
                "total_support_gems": len(supports),
                **PATCH,
            },
            "support_gems": supports,
        },
    )
    unreleased = sum(1 for g in gems if g.is_support and UNRELEASED_RE.match(g.name or ""))
    write_json(
        SUPPORT_GEMS_DIR / "metadata.json",
        {
            "dataset": "support_gems",
            "filename": "support_gems.json",
            **PATCH,
            "extracted_at": now,
            "extracted_by": "HivemindMinion (Claude Code) from HivemindOverlord's licensed PoE2 install",
            "source_files": [
                f"Bundles2/data/balance/{t}.datc64"
                for t in (
                    "skillgems",
                    "supportgems",
                    "supportgemfamily",
                    "gemeffects",
                    "gemtags",
                    "baseitemtypes",
                    "itemexperienceperlevel",
                    "grantedeffects",
                    "grantedeffectsperlevel",
                    "grantedeffectstatsets",
                    "grantedeffectstatsetsperlevel",
                    "activeskilltype",
                    "costtypes",
                    "stats",
                )
            ],
            "extractor": "scripts/extract_gems_datc64_v3.py",
            "record_count": len(supports),
            "excluded_unreleased": unreleased,
            "sha256": sha,
            "bytes": n_bytes,
            "schema_notes": [
                "Top-level keys: metadata, support_gems (keyed by granted-effect id, e.g. SupportWildfirePlayer).",
                "name = '<gem display name> Support' (back-compat); gem_name = the in-game base item name.",
                "effects = {stat_id: value} from grantedeffectstatsets ConstantStats + level-1 AdditionalStats (+ boolean stats as true). Raw stat ids, not rendered text.",
                "grants_skills = [{effect_id, name}] from gemeffects.AdditionalGrantedEffects (non-support effects only); full records in data/game/skill_gems/granted_skills.json.",
                "cost_multiplier = GEPL CostMultiplier (null when 100). spirit_cost = GEPL SpiritReservation @84.",
                "require/add/exclude_skill_types from grantedeffects SupportTypes/AddTypes/ExcludeTypes (activeskilltype ids; AND/OR/NOT are RPN operators). compatible_with = require list minus operators.",
                "gem_family from supportgems.Family -> supportgemfamily (one support per family per skill).",
                "Gems whose name starts with [DNT or [UNUSED are excluded (see excluded_unreleased).",
            ],
            "data_policy": "Extracted exclusively from the maintainer's licensed PoE2 install via the in-repo extraction pipeline. No third-party wiki / scraped data.",
        },
    )
    print(f"  support_gems.json: {len(supports)} supports ({unreleased} unreleased excluded)")

    # 3. Overlay .datc64 per-level values onto PoB-sourced skill_gems.json.
    if not args.no_overlay:
        counts = overlay_skill_gems(v1, gems, get, damage)
        det_counts = overlay_effect_details(v1, effects, sources, unique_by_mod)
        print(f"  skill_gems.json detail overlay: {det_counts}")
        granted = build_granted_skills(
            v1, effects, sources, unique_by_mod, get.typed_costs_by_effect_id()
        )
        rec_granted = reconcile_damage(
            {g["effect_id"]: damage[g["effect_id"]] for g in granted if g["effect_id"] in damage},
            v2,
        )
        g_bytes, g_sha = write_json(
            SKILL_GEMS_DIR / "granted_skills.json",
            {
                "metadata": {
                    "dataset": "granted_skills",
                    **PATCH,
                    "extracted_at": now,
                    "extractor": "scripts/extract_gems_datc64_v3.py",
                    "record_count": len(granted),
                    "by_source_type": dict(
                        collections.Counter(s["type"] for g in granted for s in g["granted_by"])
                    ),
                    "damage_reconciliation": rec_granted["summary"],
                    "source_files": [
                        f"Bundles2/data/balance/{t}.datc64"
                        for t in (
                            "grantedeffects",
                            "grantedeffectsperlevel",
                            "grantedeffectstatsets",
                            "grantedeffectstatsetsperlevel",
                            "grantedeffectlabels",
                            "activeskills",
                            "activeskilltype",
                            "gemeffects",
                            "skillgems",
                            "passiveskills",
                            "modgrantedskills",
                            "iteminherentskills",
                            "stats",
                        )
                    ],
                    "schema_notes": [
                        "One record per gemless granted skill: an effect granted by a support (gemeffects.AdditionalGrantedEffects), a secondary effect of an active gem, a passive, or an item, that has no record of its own in skill_gems.json.",
                        "gem_type is always 'Granted'; granted_skill_kind is the first of Attack/Spell/Minion/Buff/Warcry/Trap/Totem in the activeskills types, else 'Skill'.",
                        "granted_by = [{type: support|gem|passive|item_mod|base_item, ...}]. item_mod sources name uniques via uniques.json mod_ids, which come from PoB Export (uniques_source: pob2_export_mod_ids).",
                        "granted_effect.levels uses the skill_gems.json level form (base_damage / crit_chance / base_multiplier from stat set 1; stat_set_damage / stat_set_base_multiplier for later sets keyed by set index; cost/costs; cooldown seconds; attack_speed_multiplier %). Granted skills have no level requirement of their own.",
                    ],
                    "data_policy": "Extracted exclusively from the maintainer's licensed PoE2 install via the in-repo extraction pipeline.",
                },
                "granted_skills": granted,
            },
        )
        print(
            f"  granted_skills.json: {len(granted)} records, damage oracle {rec_granted['summary']}"
        )
        n_bytes, sha = write_json(v1_path, v1)
        meta_path = SKILL_GEMS_DIR / "metadata.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.update(
            {
                "bytes": n_bytes,
                "sha256": sha,
                "datc64_overlay": {
                    "extractor": "scripts/extract_gems_datc64_v3.py",
                    "applied_at": now,
                    "fields": [
                        "granted_effect.levels[*].level_requirement",
                        "granted_effect.levels[*].cost / costs",
                        "granted_effect.levels[*].spirit_reservation_flat",
                        "granted_effect.levels[*].crit_chance",
                        "granted_effect.levels[*].base_damage (added; not in PoB's v1 view)",
                        "granted_effect.levels[*].base_multiplier / attack_speed_multiplier / attack_time_ms",
                        "granted_effect.levels[*].stat_set_damage / stat_set_base_multiplier (stat sets after the first)",
                        "granted_effect.stat_sets (replaced: game-file labels, effectiveness, constant stats)",
                        "granted_by (support / gem / passive / item sources)",
                    ],
                    "detail_reconciliation": rec_det["summary"],
                    "damage_reconciliation": rec_dmg["summary"],
                    "records_overlaid": counts["overlaid"],
                    "levels_changed_vs_pob": counts["levels_changed"],
                    "oracle_reconciliation": {
                        k: {"gem_pct": v["gem_pct"], "level_pct": v["level_pct"], "gems": v["gems"]}
                        for k, v in rec["summary"].items()
                    },
                    "note": "Record shape/names/tags/stat sets come from the PoB2 oracle commit; the listed per-level values are replaced by .datc64 values (game files are authoritative). Records carry datc64_values=true when overlaid.",
                },
            }
        )
        write_json(meta_path, meta)
        print(f"  skill_gems.json overlay: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
