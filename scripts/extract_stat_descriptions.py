#!/usr/bin/env python3
"""
PoE2 stat-description extractor.

Converts the game-shipped .csd (Compiled Stat Description) files from
data/extracted/Data/statdescriptions/ into structured JSON under
data/game/stat_descriptions/.

This is the data source that should back `explain_mechanic` going forward.
Replaces hand-authored interpretation in src/knowledge/poe2_mechanics.py
with canonical in-game text + provenance.

Grammar (per PoB's parser conventions, verified against the actual files):

    description
    \\t<stat_count> <stat_id_1> [<stat_id_2> ...]
    \\t<variant_count>
    \\t\\t<range> "<template>" [handler1 handler2 ...]
    \\t...                              # <variant_count> lines total
    \\tlang "LanguageName"
    \\t<variant_count>
    \\t\\t<range> "<template>" [handlers]
    \\t...

Where:
  - <range> = `#` (default), `1`, `10`, `1|#` (>=1), `#|0` (<=0), `1|99` (1..99)
  - <template> uses `{0}`, `{1}` placeholders, `\\n` for newlines,
    `[InternalName|DisplayText]` for hyperlinks
  - <handler> is a value transform (divide_by_ten_1dp_if_required,
    negate, 60%_of_value, etc.) — preserved verbatim in v1

Other top-level constructs in .csd files:
  - `include "..."`              — pulls in another file's descriptions; skip in v1
  - `no_description <stat_id>`   — stat exists with no display text; captured to a separate list

v1 scope:
  - English templates only (other 8 languages deferred to v2 — keeps output size manageable)
  - All variants preserved (range conditions, handlers, template)
  - Source file + line for traceability
  - One JSON per source .csd file

Output layout:
    data/game/stat_descriptions/
        index.json                          # file inventory + per-file counts
        metadata.json                       # extraction provenance + sha256s
        <name>_stat_descriptions.json       # one per source .csd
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

# One shared .csd grammar (also used by csd_renderer / extract_passive_tree_v2).
from src.parsers.csd_parser import (  # noqa: E402
    parse_csd_blocks,
    read_csd_text,
    records_from_blocks,
)

SRC_DIR = PROJECT_ROOT / "data" / "extracted" / "Data" / "statdescriptions"
OUT_DIR = PROJECT_ROOT / "data" / "game" / "stat_descriptions"


# ----------------------------------------------------------------------------
# Driver
# ----------------------------------------------------------------------------


def main() -> int:
    if not SRC_DIR.exists():
        print(f"ERROR: source dir not found: {SRC_DIR}", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Discover .csd files at root level (skip recursing into specific_skill_stat_descriptions/
    # for v1 — those are per-skill and substantially expand the dataset)
    csd_files = sorted(SRC_DIR.glob("*.csd"))
    print(f"Found {len(csd_files)} root-level .csd files in {SRC_DIR}")

    per_file_results: List[Dict[str, Any]] = []
    file_outputs: Dict[str, Dict[str, Any]] = {}

    total_descriptions = 0
    total_no_descriptions = 0
    unparsed: List[Dict[str, Any]] = []  # English variant lines w/ wrong range arity
    total_variants = 0
    multi_stat = 0
    no_variant = 0

    for csd in csd_files:
        rel = csd.relative_to(SRC_DIR.parent.parent)  # data/extracted/...
        raw = csd.read_bytes()
        try:
            text = read_csd_text(csd)
        except UnicodeDecodeError as e:
            print(f"  SKIP {csd.name}: decode failed: {e}", file=sys.stderr)
            continue

        parsed = parse_csd_blocks(text)
        descriptions, no_descriptions = records_from_blocks(parsed)
        for block in parsed.blocks:
            for line in block.malformed:
                unparsed.append({"source": csd.name, "line": block.source_line, "text": line})
        out_name = csd.stem + ".json"
        out_path = OUT_DIR / out_name

        payload = {
            "schema_version": 1,
            "source_file": str(rel).replace("\\", "/"),
            "source_bytes": len(raw),
            "description_count": len(descriptions),
            "no_description_count": len(no_descriptions),
            "descriptions": descriptions,
            "no_descriptions": no_descriptions,
        }
        out_path.write_text(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        out_sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
        file_outputs[csd.name] = {
            "json_file": out_name,
            "description_count": len(descriptions),
            "no_description_count": len(no_descriptions),
            "source_bytes": len(raw),
            "out_bytes": out_path.stat().st_size,
            "sha256": out_sha,
        }
        per_file_results.append(
            {
                "source": csd.name,
                "out": out_name,
                "descriptions": len(descriptions),
                "no_descriptions": len(no_descriptions),
            }
        )
        total_descriptions += len(descriptions)
        total_no_descriptions += len(no_descriptions)
        total_variants += sum(len(d["variants"]) for d in descriptions)
        multi_stat += sum(1 for d in descriptions if len(d["stat_ids"]) > 1)
        no_variant += sum(1 for d in descriptions if not d["variants"])
        print(
            f"  {csd.name}: {len(descriptions):>5} descriptions, "
            f"{len(no_descriptions):>5} no_description, "
            f"{out_path.stat().st_size:>10,} bytes out"
        )

    # Write index.json (lightweight directory)
    index_path = OUT_DIR / "index.json"
    index_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "files": file_outputs,
                "totals": {
                    "files": len(per_file_results),
                    "descriptions": total_descriptions,
                    "no_descriptions": total_no_descriptions,
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Write metadata.json (extraction provenance)
    meta_path = OUT_DIR / "metadata.json"
    meta = {
        "dataset": "stat_descriptions",
        "filename": "index.json",
        "patch_version": "1.0",
        "patch_name": "1.0 Full Release",
        "patch_released": "2026-12-11",
        "extracted_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "extracted_by": "HivemindMinion (Claude Code) from HivemindOverlord's licensed PoE2 install",
        "source_dir": str(SRC_DIR.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "source_format": "UTF-16-LE .csd (Compiled Stat Description, PoB-compatible grammar)",
        "extractor": "scripts/extract_stat_descriptions.py",
        "file_count": len(per_file_results),
        "description_count": total_descriptions,
        "no_description_count": total_no_descriptions,
        "variant_count": total_variants,
        "multi_stat_description_count": multi_stat,
        "descriptions_without_variants": no_variant,
        "unparsed_variant_line_count": len(unparsed),
        "parser_module": "src/parsers/csd_parser.py",
        "schema_notes": [
            "schema_version=1. English-only templates. Other 8 languages deferred to v2 (size).",
            "Each description record: stat_ids (list — multi-stat blocks share one description), primary_stat_id (first of list), variants (list of {range, template, handlers, ranges, qualifier}), primary_template (first unqualified English variant template, else first variant, or null), source_line.",
            "Variant range tokens: '#' = default/any, '1' = exact value 1, '10' = exact 10, '1|#' = [1, inf], '#|0' = [-inf, 0], '1|99' = [1, 99], '!0' = any value except 0.",
            "Multi-stat blocks carry ONE range token per stat: `ranges` is the per-stat token list (stat_ids order); `range` is the same tokens space-joined (e.g. '1|# #'). Single-stat records keep the v1 shape ('#').",
            "`qualifier` is null for normal tooltip text, or 'table_only' (character-panel/table phrasing) / 'gem_quality' (quality-bonus phrasing) for alternate phrasings.",
            "Parser shared with src/parsers/csd_renderer.py (passive-tree stat text). The pre-1.0-refresh v1 parser accepted a single range token and no qualifier, so every multi-stat variant and every table_only/gem_quality variant was silently dropped.",
            "Template syntax preserves PoB conventions: '{0}' placeholders, '\\n' newlines, '[InternalName|DisplayText]' for hyperlinks.",
            "Handlers (e.g. divide_by_ten_1dp_if_required, negate, '60%_of_value') are preserved verbatim — consumers should apply them if interpreting numeric values.",
            "v1 scope: root-level .csd files only. The per-skill descriptions under specific_skill_stat_descriptions/ are NOT extracted in v1 (separate large subtree).",
            "no_descriptions captures stat IDs the game ships explicitly without display text — useful for completeness checking but not for explain_mechanic lookups.",
        ],
        "data_policy": "Extracted exclusively from the maintainer's licensed PoE2 install via the in-repo extraction pipeline. No third-party wiki / scraped data.",
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"\nWrote {index_path}")
    print(f"Wrote {meta_path}")
    print(
        f"TOTAL: {len(per_file_results)} files, "
        f"{total_descriptions:,} descriptions, "
        f"{total_no_descriptions:,} no_descriptions, "
        f"{total_variants:,} variants ({multi_stat:,} multi-stat descriptions, "
        f"{no_variant:,} without variants)"
    )
    print(f"Unparsed English variant lines: {len(unparsed)}")
    for item in unparsed[:10]:
        print(f"  {item['source']}:{item['line']}: {item['text'][:120]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
