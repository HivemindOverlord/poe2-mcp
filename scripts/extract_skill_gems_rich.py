"""
Rich-data skill_gems extractor — pulls per-skill numeric data (qualityStats,
constantStats, statSets with per-level damage arrays, baseEffectiveness)
from PoB2's Lua tables into data/game/skill_gems/skill_gems_v2.json.

Issue #119. Complements scripts/extract_skill_gems_v2.py (which despite its
filename produces the v1-shape JSON — that one extracts Gems.lua metadata
+ joined granted_effect summaries; this one extracts the deep statSets).

Usage:
    python scripts/extract_skill_gems_rich.py [--pob-clone <path>]

Defaults to C:/Users/tanki/ClaudesPathOfExile2EnhancementService/PathOfBuilding-PoE2
(the path documented in CLAUDE.md).

This script is gitignored (scripts/extract_*.py per .gitignore). The OUTPUT
JSON files at data/game/skill_gems/ are what ship.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.lua_skill_data import (  # noqa: E402
    extract_canonical_subset,
    parse_all_skill_files,
)

logger = logging.getLogger("extract_skill_gems_rich")

DEFAULT_POB_CLONE = Path("C:/Users/tanki/ClaudesPathOfExile2EnhancementService/PathOfBuilding-PoE2")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--pob-clone",
        type=Path,
        default=DEFAULT_POB_CLONE,
        help="Path to the PathOfBuilding-PoE2 clone (default: %(default)s)",
    )
    ap.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "data" / "game" / "skill_gems",
        help="Output directory (default: data/game/skill_gems/)",
    )
    args = ap.parse_args()

    skills_dir = args.pob_clone / "src" / "Data" / "Skills"
    if not skills_dir.is_dir():
        logger.error(f"PoB Skills directory not found: {skills_dir}")
        logger.error("Pass --pob-clone <path> to override.")
        return 1

    logger.info(f"Reading from: {skills_dir}")
    raw = parse_all_skill_files(skills_dir)
    file_count = sum(1 for _ in skills_dir.glob("*.lua"))
    logger.info(f"Parsed {len(raw)} skill records across {file_count} files")

    subsets = {sid: extract_canonical_subset(rec) for sid, rec in raw.items()}

    # Coverage sanity check
    with_quality = sum(1 for r in subsets.values() if r.get("qualityStats"))
    with_levels = sum(1 for r in subsets.values() if r.get("levels"))
    with_statsets = sum(1 for r in subsets.values() if r.get("statSets"))

    logger.info(
        f"Coverage: qualityStats {with_quality}/{len(subsets)}, "
        f"levels {with_levels}/{len(subsets)}, "
        f"statSets {with_statsets}/{len(subsets)}"
    )

    source_commit = _try_get_commit(args.pob_clone)

    payload = {
        "schema_version": 2,
        "skills": subsets,
    }

    args.output.mkdir(parents=True, exist_ok=True)
    out_json = args.output / "skill_gems_v2.json"
    out_meta = args.output / "metadata_v2.json"

    json_text = json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False)
    out_json.write_text(json_text, encoding="utf-8")
    sha256 = hashlib.sha256(json_text.encode("utf-8")).hexdigest()
    file_bytes = len(json_text.encode("utf-8"))

    metadata = {
        "dataset": "skill_gems_v2",
        "filename": "skill_gems_v2.json",
        "schema_version": 2,
        "patch_version": "1.0",
        "patch_name": "1.0 Full Release",
        "extracted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_repo": "PathOfBuilding-PoE2",
        "source_commit": source_commit,
        "source_files": [f"src/Data/Skills/{p.name}" for p in sorted(skills_dir.glob("*.lua"))],
        "extractor": "scripts/extract_skill_gems_rich.py",
        "record_count": len(subsets),
        "coverage": {
            "with_qualityStats": with_quality,
            "with_levels": with_levels,
            "with_statSets": with_statsets,
        },
        "sha256": sha256,
        "bytes": file_bytes,
        "schema_notes": [
            "Captures qualityStats, per-level cost/critChance/levelRequirement, "
            "and statSets with baseEffectiveness/constantStats/per-level damage arrays.",
            "PoB's mod()/flag()/skill() inline helpers are stubbed to tagged dicts "
            "(see src/parsers/lua_skill_data.py). Other PoB globals are stubbed via "
            "a catch-all metatable; unknown identifiers resolve to placeholder dicts.",
            "Lua 1-indexed arrays become Python 0-indexed lists in this JSON: "
            "levels[0] is game level 1, levels[19] is game level 20.",
        ],
        "data_policy": (
            "Sourced from the community PathOfBuilding-PoE2 repo (Lua data files "
            "co-maintained by PoB devs from publicly known game numbers). Not "
            "from the maintainer's licensed PoE2 install — this dataset "
            "complements the .datc64-extracted base data."
        ),
    }
    out_meta.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info(f"Wrote {out_json} ({file_bytes:,} bytes, sha256 {sha256[:16]}...)")
    logger.info(f"Wrote {out_meta}")
    return 0


def _try_get_commit(repo_path: Path) -> str:
    """Best-effort upstream HEAD commit. Returns 'unknown' on any failure."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return "unknown"


if __name__ == "__main__":
    sys.exit(main())
