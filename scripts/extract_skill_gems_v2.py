#!/usr/bin/env python3
"""
PoE2 skill_gems extractor — generates data/game/skill_gems/skill_gems.json.

Sources from PathOfBuilding-PoE2 origin/dev:
  - src/Data/Gems.lua          (per-gem metadata: id, tags, requirements)
  - src/Data/Skills/*.lua      (per-effect data: levels, stat sets) — 9 files

Joined via grantedEffectId per the audit (docs/SKILL_GEMS_PORT_AUDIT.md).
Output schema is the snake_case "joined view" the audit recommends.

This is gitignored (scripts/extract_*.py) — only the extracted JSON ships.
Run before refreshing data/game/skill_gems/ on a new PoB2 patch.

Usage:
    python scripts/extract_skill_gems_v2.py
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Overridable via env so the 1.0 refresh can target the read-only oracle
# checkout (POB_REPO=.../pob2-oracle-1.0 POB_REF=HEAD).
POB_REPO = Path(
    os.environ.get(
        "POB_REPO", r"C:\Users\tanki\ClaudesPathOfExile2EnhancementService\PathOfBuilding-PoE2"
    )
)
POB_REF = os.environ.get("POB_REF", "origin/dev")

OUTPUT_DIR = PROJECT_ROOT / "data" / "game" / "skill_gems"
OUTPUT_JSON = OUTPUT_DIR / "skill_gems.json"
OUTPUT_META = OUTPUT_DIR / "metadata.json"

GEMS_LUA_PATH = "src/Data/Gems.lua"
SKILLS_LUA_PATHS = [
    "src/Data/Skills/act_dex.lua",
    "src/Data/Skills/act_int.lua",
    "src/Data/Skills/act_str.lua",
    "src/Data/Skills/sup_dex.lua",
    "src/Data/Skills/sup_int.lua",
    "src/Data/Skills/sup_str.lua",
    "src/Data/Skills/minion.lua",
    "src/Data/Skills/other.lua",
    "src/Data/Skills/spectre.lua",
]


# ----------------------------------------------------------------------------
# Lua sourcing — pull from PoB2 git tree (don't touch the local checkout)
# ----------------------------------------------------------------------------


def git_show(ref: str, path: str) -> str:
    """Return the contents of `path` at `ref` in the PoB2 repo, as a string."""
    result = subprocess.run(
        ["git", "-C", str(POB_REPO), "show", f"{ref}:{path}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout


def get_pob_commit_sha(ref: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(POB_REPO), "rev-parse", ref],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def get_pob_commit_date(ref: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(POB_REPO), "log", "-1", "--format=%aI", ref],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


# ----------------------------------------------------------------------------
# Gems.lua parser
# ----------------------------------------------------------------------------
#
# Format (per fire 10 scout):
#   return {
#     ["Metadata/Items/Gems/SkillGemX"] = {
#         name = "X", baseTypeName = "X", gameId = "Metadata/...",
#         variantId = "X", grantedEffectId = "XPlayer",
#         additionalStatSet1 = "...",  -- optional
#         tags = { foo = true, bar = true, },
#         gemType = "Spell", tagString = "AoE, Cold",
#         weaponRequirements = "One Hand Mace, ...",  -- optional, attacks only
#         reqStr = 0, reqDex = 0, reqInt = 100,
#         Tier = 1, naturalMaxLevel = 20,
#     },
#     ...
#   }

# Top-level entry: ["<key>"] = { ... } where the { ... } may contain nested {}s
GEM_ENTRY_RE = re.compile(
    r'\[\s*"(?P<key>Metadata/Items/Gems/[^"]+)"\s*\]\s*=\s*\{',
    re.DOTALL,
)


def _find_balanced_brace(text: str, open_idx: int) -> int:
    """Return index of the matching '}' for the '{' at open_idx. Handles strings."""
    depth = 1
    i = open_idx + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            # Skip string literal — naive (no escaped quotes in PoB data, verified)
            i += 1
            while i < n and text[i] != '"':
                i += 1
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError(f"Unbalanced braces starting at {open_idx}")


def _extract_string_field(block: str, field: str) -> Optional[str]:
    """Match `field = "value"`. Returns None if not present."""
    m = re.search(rf'\b{re.escape(field)}\s*=\s*"([^"]*)"', block)
    return m.group(1) if m else None


def _extract_int_field(block: str, field: str) -> Optional[int]:
    """Match `field = N` (signed int). Returns None if not present."""
    m = re.search(rf"\b{re.escape(field)}\s*=\s*(-?\d+)\b", block)
    return int(m.group(1)) if m else None


def _extract_tags_table(block: str) -> List[str]:
    """Parse `tags = { foo = true, bar = true, }` into ["foo", "bar"]. Ignores
    `... = false` entries (rare but possible)."""
    m = re.search(r"\btags\s*=\s*\{([^}]*)\}", block, re.DOTALL)
    if not m:
        return []
    inner = m.group(1)
    return re.findall(r"(\w+)\s*=\s*true", inner)


def parse_gems_lua(text: str) -> Dict[str, Dict[str, Any]]:
    """Parse Gems.lua into {gem_id: {fields...}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for m in GEM_ENTRY_RE.finditer(text):
        key = m.group("key")
        open_idx = m.end() - 1  # position of '{'
        try:
            close_idx = _find_balanced_brace(text, open_idx)
        except ValueError:
            continue
        block = text[open_idx + 1 : close_idx]

        record: Dict[str, Any] = {"gem_id": key}
        for s_field, dest in [
            ("name", "name"),
            ("baseTypeName", "base_type_name"),
            ("variantId", "variant_id"),
            ("grantedEffectId", "granted_effect_id"),
            ("additionalStatSet1", "additional_stat_set_1"),
            ("additionalStatSet2", "additional_stat_set_2"),
            ("gemType", "gem_type"),
            ("tagString", "tag_string"),
            ("weaponRequirements", "weapon_requirements"),
        ]:
            v = _extract_string_field(block, s_field)
            if v is not None:
                record[dest] = v
        for i_field, dest in [
            ("reqStr", "req_str"),
            ("reqDex", "req_dex"),
            ("reqInt", "req_int"),
            ("Tier", "tier"),
            ("naturalMaxLevel", "natural_max_level"),
        ]:
            v = _extract_int_field(block, i_field)
            if v is not None:
                record[dest] = v
        record["tags"] = _extract_tags_table(block)
        out[key] = record
    return out


# ----------------------------------------------------------------------------
# Skills/*.lua parser
# ----------------------------------------------------------------------------
#
# Format (per fire 10 scout):
#   skills["EffectId"] = {
#       name = "...", baseTypeName = "...", icon = "...", color = N,
#       description = "...",
#       skillTypes = { [SkillType.Spell] = true, ... },
#       castTime = 1.1,                                    -- optional
#       qualityStats = { { "stat_id", value }, ... },      -- optional
#       levels = {
#           [1] = { critChance = 9, levelRequirement = 0, cost = { Mana = 8, }, ... },
#           ...
#       },
#       statSets = {
#           [1] = {
#               label = "...", baseEffectiveness = 1.75,
#               incrementalEffectiveness = 0.13,
#               -- statMap, baseFlags, constantStats, stats ... (skipped in v1)
#           },
#           ...
#       },
#   }

SKILL_ENTRY_RE = re.compile(
    r'\bskills\[\s*"(?P<key>[^"]+)"\s*\]\s*=\s*\{',
    re.DOTALL,
)


def _extract_float_field(block: str, field: str) -> Optional[float]:
    m = re.search(rf"\b{re.escape(field)}\s*=\s*(-?\d+(?:\.\d+)?)\b", block)
    return float(m.group(1)) if m else None


def _extract_skill_types(block: str) -> List[str]:
    """skillTypes = { [SkillType.Spell] = true, [SkillType.Projectile] = true } ->
    ['Spell', 'Projectile']."""
    m = re.search(r"\bskillTypes\s*=\s*\{([^}]*)\}", block, re.DOTALL)
    if not m:
        return []
    return re.findall(r"\[\s*SkillType\.(\w+)\s*\]\s*=\s*true", m.group(1))


def _extract_levels(block: str) -> Dict[int, Dict[str, Any]]:
    """Parse the levels = { [1] = {...}, ... } block. Returns {level_int: data}.
    We extract a small set of widely-used fields per level: critChance,
    levelRequirement, cost (just the first {Type = N} pair), cooldown,
    PvPDamageMultiplier. Other per-level fields (effectivenessMultiplier, etc.)
    vary by skill and aren't surfaced in v1.
    """
    m = re.search(r"\blevels\s*=\s*\{", block)
    if not m:
        return {}
    try:
        close = _find_balanced_brace(block, m.end() - 1)
    except ValueError:
        return {}
    body = block[m.end() : close]

    out: Dict[int, Dict[str, Any]] = {}
    for em in re.finditer(r"\[\s*(\d+)\s*\]\s*=\s*\{", body):
        lvl = int(em.group(1))
        try:
            eclose = _find_balanced_brace(body, em.end() - 1)
        except ValueError:
            continue
        ebody = body[em.end() : eclose]
        rec: Dict[str, Any] = {}
        for ff, dest in [
            ("critChance", "crit_chance"),
            ("levelRequirement", "level_requirement"),
            ("cooldown", "cooldown"),
            ("PvPDamageMultiplier", "pvp_damage_multiplier"),
        ]:
            v = _extract_float_field(ebody, ff)
            if v is not None:
                rec[dest] = v
        cm = re.search(r"\bcost\s*=\s*\{\s*(\w+)\s*=\s*(\d+)", ebody)
        if cm:
            rec["cost"] = {"type": cm.group(1), "value": int(cm.group(2))}
        # Spirit reservation (data-correctness campaign C1, 2026-06-12):
        # persistent skills carry spiritReservationFlat per level — the field
        # the old extractor dropped, which left reservations absent from the
        # canonical dataset entirely.
        rm = re.search(r"\bspiritReservationFlat\s*=\s*(\d+)", ebody)
        if rm:
            rec["spirit_reservation_flat"] = int(rm.group(1))
        rm2 = re.search(r"\breservationFlat\s*=\s*(\d+)", ebody)
        if rm2:
            rec["reservation_flat"] = int(rm2.group(1))
        out[lvl] = rec
    return out


def _extract_stat_sets(block: str) -> List[Dict[str, Any]]:
    """Parse statSets = { [1] = {...}, [2] = {...}, ... }. v1 extracts label,
    baseEffectiveness, incrementalEffectiveness. statMap / baseFlags /
    constantStats / stats lists are skipped (they require structural parsing
    that's out of scope for v1)."""
    m = re.search(r"\bstatSets\s*=\s*\{", block)
    if not m:
        return []
    try:
        close = _find_balanced_brace(block, m.end() - 1)
    except ValueError:
        return []
    body = block[m.end() : close]

    out: List[Dict[str, Any]] = []
    for sm in re.finditer(r"\[\s*(\d+)\s*\]\s*=\s*\{", body):
        try:
            sclose = _find_balanced_brace(body, sm.end() - 1)
        except ValueError:
            continue
        sbody = body[sm.end() : sclose]
        rec: Dict[str, Any] = {"index": int(sm.group(1))}
        label = _extract_string_field(sbody, "label")
        if label is not None:
            rec["label"] = label
        for ff, dest in [
            ("baseEffectiveness", "base_effectiveness"),
            ("incrementalEffectiveness", "incremental_effectiveness"),
            ("damageIncrementalEffectiveness", "damage_incremental_effectiveness"),
        ]:
            v = _extract_float_field(sbody, ff)
            if v is not None:
                rec[dest] = v
        out.append(rec)
    return out


def parse_skills_lua(text: str) -> Dict[str, Dict[str, Any]]:
    """Parse one Skills/*.lua file into {effect_id: {fields...}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for m in SKILL_ENTRY_RE.finditer(text):
        key = m.group("key")
        open_idx = m.end() - 1
        try:
            close_idx = _find_balanced_brace(text, open_idx)
        except ValueError:
            continue
        block = text[open_idx + 1 : close_idx]
        record: Dict[str, Any] = {"effect_id": key}
        for sf, dest in [
            ("name", "name"),
            ("baseTypeName", "base_type_name"),
            ("description", "description"),
        ]:
            v = _extract_string_field(block, sf)
            if v is not None:
                record[dest] = v
        for ff, dest in [("castTime", "cast_time"), ("color", "color_int")]:
            v = _extract_float_field(block, ff)
            if v is not None:
                if dest == "color_int":
                    record["color"] = int(v)
                else:
                    record[dest] = v
        record["skill_types"] = _extract_skill_types(block)
        levels = _extract_levels(block)
        if levels:
            record["levels"] = {str(k): v for k, v in levels.items()}
        stat_sets = _extract_stat_sets(block)
        if stat_sets:
            record["stat_sets"] = stat_sets
        out[key] = record
    return out


# ----------------------------------------------------------------------------
# Pipeline
# ----------------------------------------------------------------------------


def main() -> int:
    print(f"Ghost reporting — skill_gems extraction starting against {POB_REF}")

    # Verify PoB2 repo exists
    if not POB_REPO.exists():
        print(f"ERROR: PoB2 repo not found at {POB_REPO}", file=sys.stderr)
        return 1

    pob_sha = get_pob_commit_sha(POB_REF)
    pob_date = get_pob_commit_date(POB_REF)
    print(f"PoB2 ref: {POB_REF} = {pob_sha} ({pob_date})")

    # --- Stage 1: Gems.lua ---
    print(f"Reading {GEMS_LUA_PATH}...")
    gems_text = git_show(POB_REF, GEMS_LUA_PATH)
    gems = parse_gems_lua(gems_text)
    print(f"  Parsed {len(gems)} gem entries")

    # --- Stage 2: Skills/*.lua (9 files) ---
    print("Reading Skills/*.lua...")
    effects: Dict[str, Dict[str, Any]] = {}
    per_file_counts: Dict[str, int] = {}
    for skills_path in SKILLS_LUA_PATHS:
        text = git_show(POB_REF, skills_path)
        parsed = parse_skills_lua(text)
        per_file_counts[skills_path] = len(parsed)
        # Merge — later files don't override earlier ones in the unlikely case
        # of key collisions (PoB2 doesn't repeat keys across files in practice)
        for k, v in parsed.items():
            effects.setdefault(k, v)
        print(f"  {skills_path}: {len(parsed)} effects")
    print(f"  Total: {len(effects)} effect entries across 9 files")

    # --- Stage 3: join ---
    print("Joining gems -> effects via granted_effect_id...")
    records: List[Dict[str, Any]] = []
    matched = 0
    for gem_id, gem in sorted(gems.items()):
        granted = gem.get("granted_effect_id")
        rec: Dict[str, Any] = {
            "gem_id": gem.get("gem_id"),
            "variant_id": gem.get("variant_id"),
            "name": gem.get("name"),
            "base_type_name": gem.get("base_type_name"),
            "gem_type": gem.get("gem_type"),
            "tier": gem.get("tier"),
            "natural_max_level": gem.get("natural_max_level"),
            "requirements": {
                "str": gem.get("req_str", 0),
                "dex": gem.get("req_dex", 0),
                "int": gem.get("req_int", 0),
            },
            "weapon_requirements": gem.get("weapon_requirements"),
            "tags": gem.get("tags", []),
            "tag_string": gem.get("tag_string"),
            "additional_stat_sets": [
                v
                for v in (gem.get("additional_stat_set_1"), gem.get("additional_stat_set_2"))
                if v is not None
            ],
        }
        effect = effects.get(granted) if granted else None
        if effect:
            matched += 1
            rec["granted_effect"] = {
                "effect_id": effect.get("effect_id"),
                "skill_types": effect.get("skill_types", []),
                "cast_time": effect.get("cast_time"),
                "levels": effect.get("levels", {}),
                "stat_sets": effect.get("stat_sets", []),
            }
        else:
            rec["granted_effect"] = None
        records.append(rec)

    print(f"  Joined: {matched}/{len(records)} gems have a matching granted_effect")

    # --- Stage 4: write output ---
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    payload = {
        "schema_version": 1,
        "skill_gems": records,
    }
    OUTPUT_JSON.write_text(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    out_bytes = OUTPUT_JSON.stat().st_size
    sha = hashlib.sha256(OUTPUT_JSON.read_bytes()).hexdigest()
    print(f"Wrote {OUTPUT_JSON} ({out_bytes:,} bytes, sha256={sha[:16]}...)")

    meta = {
        "dataset": "skill_gems",
        "filename": "skill_gems.json",
        "patch_version": "1.0",
        "patch_name": "1.0 Full Release",
        "patch_released": "2026-12-11",
        "extracted_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "extracted_by": "HivemindMinion (Claude Code) — port of scripts/extract_skill_gems_v2.py",
        "source_repo": "PathOfBuilding-Community/PathOfBuilding-PoE2",
        "source_ref": POB_REF,
        "source_commit": pob_sha,
        "source_commit_date": pob_date,
        "source_files": [GEMS_LUA_PATH] + SKILLS_LUA_PATHS,
        "extractor": "scripts/extract_skill_gems_v2.py",
        "record_count": len(records),
        "matched_effect_count": matched,
        "unmatched_count": len(records) - matched,
        "per_skills_file_counts": per_file_counts,
        "bytes": out_bytes,
        "sha256": sha,
        "schema_notes": [
            "schema_version=1. One record per gem (joined view): Gems.lua metadata + matched Skills/*.lua granted_effect.",
            "granted_effect MAY be null when grantedEffectId is missing or doesn't appear in any Skills file (e.g. UI-only gems, legacy entries).",
            "Per-level data extracts: crit_chance, level_requirement, cost ({type, value} for the first cost type only), cooldown, pvp_damage_multiplier.",
            "stat_sets v1 extracts: index, label, base_effectiveness, incremental_effectiveness, damage_incremental_effectiveness. The full statMap / baseFlags / constantStats / stats lists are NOT extracted in v1 — they need structural Lua parsing.",
            "additional_stat_sets is a list of effect_id strings referenced from Gems.lua; consumers can look those up in Skills/*.lua separately.",
            "Snake_case keys throughout, matching other data/game/ datasets.",
        ],
        "data_policy": "Extracted from the upstream PathOfBuilding-PoE2 community repo (open-source). No third-party wiki / scraped data.",
    }
    OUTPUT_META.write_text(
        json.dumps(meta, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Wrote {OUTPUT_META}")
    print("Mission complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
