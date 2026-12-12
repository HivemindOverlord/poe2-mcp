"""
Per-skill stat-description extractor.

Walks data/extracted/Data/statdescriptions/specific_skill_stat_descriptions/
(recursive), parses each .csd via src/parsers/csd_parser.py (the shared grammar), and bundles the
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

from src.parsers.csd_parser import (  # noqa: E402
    parse_csd_blocks,
    read_csd_text,
    records_from_blocks,
)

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
    total_variants = 0
    multi_stat = 0
    no_variant = 0
    unparsed: List[Dict[str, Any]] = []  # English variant lines w/ wrong range arity

    for csd in csd_files:
        rel = csd.relative_to(SRC_DIR).as_posix()

        raw = csd.read_bytes()
        try:
            text = read_csd_text(csd)
        except UnicodeDecodeError as e:
            print(f"  SKIP {rel}: decode failed: {e}", file=sys.stderr)
            files_skipped += 1
            continue

        parsed = parse_csd_blocks(text)
        descriptions, no_descriptions = records_from_blocks(parsed)
        for block in parsed.blocks:
            for line in block.malformed:
                unparsed.append({"source": rel, "line": block.source_line, "text": line})
        total_variants += sum(len(d["variants"]) for d in descriptions)
        multi_stat += sum(1 for d in descriptions if len(d["stat_ids"]) > 1)
        no_variant += sum(1 for d in descriptions if not d["variants"])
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
        "variant_count": total_variants,
        "multi_stat_description_count": multi_stat,
        "descriptions_without_variants": no_variant,
        "unparsed_variant_line_count": len(unparsed),
        "sha256": sha,
        "bytes": bytes_out,
        "schema_notes": [
            "Closes the v2 scope deferred from PR #98 (which shipped 18 root-level files).",
            "Bundle keyed by relative path under specific_skill_stat_descriptions/ - keeps"
            " per-skill organization but consumers only need a single file load.",
            "English-only templates. Each per_skill[rel] is a {descriptions, no_descriptions,"
            " source_relpath, ...} dict matching the root per-file shape.",
            "Variant range tokens: '#' = default/any, '1' = exact value 1, '10' = exact 10,"
            " '1|#' = [1, inf], '#|0' = [-inf, 0], '1|99' = [1, 99], '!0' = not 0.",
            "Each variant: {range, template, handlers, ranges, qualifier}. Multi-stat blocks"
            " carry one range token per stat: `ranges` is the list, `range` the space-joined"
            " string. `qualifier` is null, 'table_only' or 'gem_quality'.",
            "Parser shared with scripts/extract_stat_descriptions.py and"
            " src/parsers/csd_renderer.py. The earlier parser accepted one range token and no"
            " qualifier, silently dropping multi-stat and table_only/gem_quality variants.",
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
    print(
        f"Variants:        {total_variants:,} ({multi_stat:,} multi-stat descriptions,"
        f" {no_variant:,} without variants)"
    )
    print(f"Unparsed English variant lines: {len(unparsed)}")
    for item in unparsed[:10]:
        print(f"  {item['source']}:{item['line']}: {item['text'][:120]}")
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
