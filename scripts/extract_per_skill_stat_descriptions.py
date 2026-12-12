"""
Per-skill stat-description extractor.

Walks data/extracted/Data/statdescriptions/specific_skill_stat_descriptions/
(recursive), parses each .csd via src/parsers/csd_parser.py, and bundles the
result into a single JSON at
data/game/stat_descriptions/per_skill_stat_descriptions.json.

Closes the deferred-from-PR-#98 scope: v1 shipped 18 root-level files
(16,533 descriptions); this ships the per-skill subdirectory (~296 files).

Usage:
    python scripts/extract_per_skill_stat_descriptions.py

Script is gitignored (scripts/extract_*.py per .gitignore). The OUTPUT
JSON at data/game/stat_descriptions/ is what ships.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.parsers.csd_parser import parse_csd  # noqa: E402

SRC_DIR = (
    PROJECT_ROOT
    / "data"
    / "extracted"
    / "Data"
    / "statdescriptions"
    / "specific_skill_stat_descriptions"
)
OUT_DIR = PROJECT_ROOT / "data" / "game" / "stat_descriptions"
OUT_FILE = OUT_DIR / "per_skill_stat_descriptions.json"
OUT_META = OUT_DIR / "per_skill_metadata.json"


def main() -> int:
    if not SRC_DIR.exists():
        print(f"ERROR: source dir not found: {SRC_DIR}", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Walk recursively to catch the nested `ancestral_cry/statset_1.csd` etc.
    csd_files = sorted(SRC_DIR.rglob("*.csd"))
    print(f"Found {len(csd_files)} .csd files under {SRC_DIR.relative_to(PROJECT_ROOT)}")

    # Per-skill bundle keyed by relative path (e.g. "ball_lightning.csd" or
    # "ancestral_cry/statset_1.csd"). This preserves the source organization
    # while keeping consumers happy with a single file load.
    per_skill: Dict[str, Dict[str, Any]] = {}

    total_descriptions = 0
    total_no_descriptions = 0
    files_processed = 0
    files_skipped = 0

    for csd in csd_files:
        rel = csd.relative_to(SRC_DIR).as_posix()

        try:
            raw = csd.read_bytes()
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            # Some files might use utf-16-le without BOM. Try that fallback.
            try:
                text = raw.decode("utf-16-le", errors="ignore")
            except Exception as e:
                print(f"  SKIP {rel}: decode failed: {e}", file=sys.stderr)
                files_skipped += 1
                continue

        descriptions, no_descriptions = parse_csd(text, rel)
        per_skill[rel] = {
            "skill_key": _skill_key_from_rel(rel),
            "source_relpath": (
                "data/extracted/Data/statdescriptions/specific_skill_stat_descriptions/" + rel
            ),
            "source_bytes": len(raw),
            "description_count": len(descriptions),
            "no_description_count": len(no_descriptions),
            "descriptions": descriptions,
            "no_descriptions": no_descriptions,
        }
        total_descriptions += len(descriptions)
        total_no_descriptions += len(no_descriptions)
        files_processed += 1

    # Write bundle.
    payload = {
        "schema_version": 1,
        "source_dir": str(SRC_DIR.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "file_count": files_processed,
        "skipped_count": files_skipped,
        "description_count": total_descriptions,
        "no_description_count": total_no_descriptions,
        "per_skill": per_skill,
    }
    json_text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    OUT_FILE.write_text(json_text, encoding="utf-8")
    sha = hashlib.sha256(json_text.encode("utf-8")).hexdigest()
    bytes_out = len(json_text.encode("utf-8"))

    # Write metadata.
    metadata = {
        "dataset": "per_skill_stat_descriptions",
        "filename": "per_skill_stat_descriptions.json",
        "schema_version": 1,
        "patch_version": "1.0",
        "patch_name": "1.0 Full Release",
        "extracted_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_dir": str(SRC_DIR.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "source_format": "UTF-16-LE .csd (Compiled Stat Description, PoB-compatible grammar)",
        "extractor": "scripts/extract_per_skill_stat_descriptions.py",
        "parser_module": "src/parsers/csd_parser.py",
        "file_count": files_processed,
        "skipped_count": files_skipped,
        "description_count": total_descriptions,
        "no_description_count": total_no_descriptions,
        "sha256": sha,
        "bytes": bytes_out,
        "schema_notes": [
            "Closes the v2 scope deferred from PR #98 (which shipped 18 root-level files).",
            "Bundle keyed by relative path under specific_skill_stat_descriptions/ - keeps"
            " per-skill organization but consumers only need a single file load.",
            "English-only templates. Each per_skill[rel] is a {descriptions, no_descriptions,"
            " source_relpath, ...} dict matching the v1 per-file shape.",
            "Variant range tokens: '#' = default/any, '1' = exact value 1, '10' = exact 10,"
            " '1|#' = [1, inf], '#|0' = [-inf, 0], '1|99' = [1, 99].",
        ],
        "data_policy": (
            "Sourced exclusively from the maintainer's licensed PoE2 install via the "
            "in-repo extraction pipeline. No third-party wiki / scraped data."
        ),
    }
    OUT_META.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Files processed: {files_processed} ({files_skipped} skipped)")
    print(f"Descriptions:    {total_descriptions:,}")
    print(f"no_description:  {total_no_descriptions:,}")
    print(f"Wrote {OUT_FILE.relative_to(PROJECT_ROOT)} ({bytes_out:,} bytes, sha {sha[:16]}...)")
    print(f"Wrote {OUT_META.relative_to(PROJECT_ROOT)}")
    return 0


def _skill_key_from_rel(rel: str) -> str:
    """Derive a stable skill key from a relative path.

    'ball_lightning.csd' -> 'ball_lightning'
    'ancestral_cry/statset_1.csd' -> 'ancestral_cry/statset_1'
    """
    if rel.endswith(".csd"):
        rel = rel[:-4]
    return rel


if __name__ == "__main__":
    sys.exit(main())
