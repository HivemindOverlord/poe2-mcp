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
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "data" / "extracted" / "Data" / "statdescriptions"
OUT_DIR = PROJECT_ROOT / "data" / "game" / "stat_descriptions"


# ----------------------------------------------------------------------------
# Parser
# ----------------------------------------------------------------------------

VARIANT_LINE_RE = re.compile(
    r"^\s*"
    r"(?P<range>\S+)"  # range token (#, 1, 10, 1|#, #|0, etc.)
    r"\s+"
    r'"(?P<template>(?:[^"\\]|\\.)*)"'  # quoted template, allows escaped chars
    r"(?:\s+(?P<handlers>.+))?"  # optional handler list
    r"\s*$"
)


def parse_csd(text: str, source_relpath: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse one .csd file.

    Returns (descriptions, no_descriptions) where:
      descriptions   = list of {stat_ids, variants, source_line}
      no_descriptions = list of {stat_id, source_line}

    Both lists in source order.
    """
    lines = text.splitlines()
    n = len(lines)
    i = 0
    descriptions: List[Dict[str, Any]] = []
    no_descriptions: List[Dict[str, Any]] = []

    while i < n:
        raw = lines[i]
        stripped = raw.strip()

        # Skip blank, include directives, comments
        if not stripped or stripped.startswith("include "):
            i += 1
            continue

        # no_description one-liner: "no_description <stat_id>"
        if stripped.startswith("no_description "):
            no_descriptions.append(
                {
                    "stat_id": stripped[len("no_description ") :].strip(),
                    "source_line": i + 1,
                }
            )
            i += 1
            continue

        # description block
        if stripped == "description":
            block_start_line = i + 1
            i += 1
            if i >= n:
                break

            # Next line: <stat_count> <stat_id_1> [<stat_id_2> ...]
            header = lines[i].strip().split()
            try:
                stat_count = int(header[0])
            except (ValueError, IndexError):
                # Malformed — skip
                i += 1
                continue
            stat_ids = header[1 : 1 + stat_count]
            i += 1

            # Now expect <variant_count>, then variant lines, then optional lang blocks
            english_variants: List[Dict[str, Any]] = []
            other_languages: List[str] = []  # just record which langs are present

            current_lang = "English"  # implicit default
            while i < n:
                vline = lines[i]
                vstrip = vline.strip()

                # End of block: next `description`, `no_description`, blank-then-something,
                # or top-level non-tab line that's not `lang "..."`
                if vstrip == "description" or vstrip.startswith("no_description "):
                    break
                if not vstrip:
                    # Blank line — peek ahead. Two consecutive blanks OR next-non-blank-is-top-level
                    # ends the block. Single blank inside a block is tolerated.
                    j = i + 1
                    while j < n and not lines[j].strip():
                        j += 1
                    if j >= n:
                        i = j
                        break
                    next_nonblank = lines[j].strip()
                    if next_nonblank == "description" or next_nonblank.startswith(
                        "no_description "
                    ):
                        i = j
                        break
                    # Otherwise: it's a continuation; advance past the blank
                    i = j
                    continue

                # lang "Foo" — switches the current language; we only collect English variants
                if vstrip.startswith("lang "):
                    m = re.match(r'lang\s+"([^"]*)"', vstrip)
                    if m:
                        current_lang = m.group(1)
                        if (
                            current_lang
                            and current_lang not in other_languages
                            and current_lang != "English"
                        ):
                            other_languages.append(current_lang)
                    i += 1
                    continue

                # First non-blank inside the block, before any `lang`, is the English variant_count
                # then N variant lines. After a `lang`, same pattern.
                # We're sitting on a count line OR a variant line.
                # Try parsing as variant first; if it matches, treat as one; else assume count line.
                vmatch = VARIANT_LINE_RE.match(vline)
                if vmatch and current_lang == "English":
                    english_variants.append(
                        {
                            "range": vmatch.group("range"),
                            "template": vmatch.group("template"),
                            "handlers": (vmatch.group("handlers") or "").split(),
                        }
                    )
                    i += 1
                    continue
                elif vmatch:
                    # Non-English variant — skip
                    i += 1
                    continue

                # Not a variant line — likely a variant_count line. Skip (count is informational;
                # we already collect variants by walking until block end).
                # Could also be malformed — log and skip.
                i += 1

            if stat_ids:
                descriptions.append(
                    {
                        "stat_ids": stat_ids,
                        "primary_stat_id": stat_ids[0],
                        "variants": english_variants,
                        "primary_template": (
                            english_variants[0]["template"] if english_variants else None
                        ),
                        "languages_available": ["English"] + other_languages,
                        "source_line": block_start_line,
                    }
                )
            continue

        # Unrecognized top-level line — skip
        i += 1

    return descriptions, no_descriptions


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

    for csd in csd_files:
        rel = csd.relative_to(SRC_DIR.parent.parent)  # data/extracted/...
        raw = csd.read_bytes()
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError as e:
            print(f"  SKIP {csd.name}: utf-16 decode failed: {e}", file=sys.stderr)
            continue

        descriptions, no_descriptions = parse_csd(text, str(rel))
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
        "schema_notes": [
            "schema_version=1. English-only templates. Other 8 languages deferred to v2 (size).",
            "Each description record: stat_ids (list — multi-stat blocks share one description), primary_stat_id (first of list), variants (list of {range, template, handlers}), primary_template (first English variant template, or null), source_line.",
            "Variant range tokens: '#' = default/any, '1' = exact value 1, '10' = exact 10, '1|#' = [1, inf], '#|0' = [-inf, 0], '1|99' = [1, 99].",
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
        f"{total_no_descriptions:,} no_descriptions"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
