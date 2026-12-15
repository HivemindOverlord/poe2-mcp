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


def build_support_gems(gems, sgt, get) -> Dict[str, Dict[str, Any]]:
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
    supports = build_support_gems(gems, sgt, get)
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
                    ],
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
