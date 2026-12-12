"""
Parser for PoE2 Compiled Stat Description (.csd) files — the ONE grammar.

The .csd files at data/extracted/Data/statdescriptions/ are UTF-16-LE
text files that follow a small declarative grammar (described in PoB's
Modules/StatDescriber.lua). This module is the structural parser shared by
every consumer of raw .csd text:

  - scripts/extract_stat_descriptions.py           (root-level dataset)
  - scripts/extract_per_skill_stat_descriptions.py (per-skill dataset)
  - src/parsers/csd_renderer.py                    (stat -> tooltip renderer
                                                    used by extract_passive_tree_v2)

Lives in its own light module (no SQLAlchemy / no mcp_server imports) so the
extractors and unit tests don't pay any heavy import cost.

Data flow:
    read_csd_text(path)       -> str            (BOM-aware UTF-16 / UTF-8 decode)
    parse_csd_blocks(text)    -> CsdFile        (typed blocks, raw tokens)
      ├─ parse_csd(text, rel) -> (descriptions, no_descriptions) JSON dicts
      └─ csd_renderer._parse_csd -> render-ready scope (limits, handlers)

Grammar (single .csd file):

    include "Data/StatDescriptions/<parent>.csd"
    no_description <stat_id>
    description
    \\t<stat_count> <stat_id_1> [<stat_id_2> ...]
    \\t<variant_count>
    \\t\\t<limit_1> [<limit_2> ...] [qualifier] "<template>" [handler idx ...]
    \\t...                              # <variant_count> lines total
    \\tlang "LanguageName"
    \\t<variant_count>
    \\t\\t<limits...> "<template>" [handlers]

Where:
  - ONE <limit> token PER STAT in the block (this is what the pre-1.0 v1
    parser got wrong — it accepted a single token, silently dropping every
    multi-stat variant). Each token is `#` (any), `N` (exact), `!N` (not N),
    `lo|hi` with either side `#` (open), e.g. `1|#`, `#|-1`, `1|99`.
  - [qualifier] is an optional bare word between limits and template:
    `table_only` (character-panel / table phrasing), `gem_quality`
    (quality-bonus phrasing). Unqualified variants are the tooltip text.
  - <template> uses `{0}`/`{1:+d}` placeholders, `\\n` newlines,
    `[InternalName|DisplayText]` hyperlinks.
  - handlers are `<name> <stat_index>` pairs (negate 1,
    divide_by_ten_1dp_if_required 2, ...) plus `reminderstring <Name>` —
    preserved verbatim as a token list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_INCLUDE_RE = re.compile(r'^include\s+"([^"]*)"')
_LANG_RE = re.compile(r'^lang\s+"([^"]*)"')
_STATS_LINE_RE = re.compile(r"^(\d+)\s+(.+)$")
# One limit token: #, N, !N, or lo|hi where either side is N or #.
_LIMIT_TOKEN_RE = re.compile(r"^(?:#|-?\d+|!-?\d+|(?:-?\d+|#)\|(?:-?\d+|#))$")
_QUALIFIER_RE = re.compile(r"^[A-Za-z_]\w*$")
_DESCRIPTION_HEADS = ("description", "handed_description")


@dataclass
class CsdVariant:
    """One variant line, raw tokens only (no value semantics applied)."""

    limits: List[str]  # one raw token per stat, e.g. ["1|#", "#"]
    template: str  # raw template, markup intact
    handlers: List[str]  # raw trailing tokens, e.g. ["negate", "1"]
    qualifier: Optional[str] = None  # "table_only" / "gem_quality" / None


@dataclass
class CsdBlock:
    stat_ids: List[str]
    source_line: int  # 1-based line of the `description` keyword
    variants: List[CsdVariant] = field(default_factory=list)  # English only
    languages: List[str] = field(default_factory=lambda: ["English"])
    # English variant lines whose limit count != stat count (kept out of
    # `variants`; surfaced so extractors can report anything still unparsed).
    malformed: List[str] = field(default_factory=list)


@dataclass
class CsdFile:
    include: Optional[str]  # parent path from the last `include "..."`, as written
    blocks: List[CsdBlock]
    no_descriptions: List[Tuple[str, int]]  # (stat_id, 1-based source line)


def read_csd_text(path: Path) -> str:
    """Decode a .csd file (UTF-16-LE with/without BOM, or UTF-8) and strip BOM."""
    raw = Path(path).read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16")
    elif raw[1:2] == b"\x00":
        text = raw.decode("utf-16-le")
    else:
        text = raw.decode("utf-8")
    return text.lstrip("﻿")


def parse_variant_line(line: str) -> Optional[CsdVariant]:
    """Parse `<limits...> [qualifier] "<template>" [handlers...]`.

    Returns None for anything that isn't a variant line (variant-count lines,
    stats lines, keywords). Limits arity is NOT checked here — the caller
    knows the block's stat count.
    """
    q1 = line.find('"')
    if q1 < 0:
        return None
    q2 = line.find('"', q1 + 1)
    if q2 < 0:
        return None
    prefix = line[:q1].split()
    qualifier: Optional[str] = None
    if prefix and _QUALIFIER_RE.match(prefix[-1]):
        qualifier = prefix.pop()
    if not prefix or not all(_LIMIT_TOKEN_RE.match(tok) for tok in prefix):
        return None
    return CsdVariant(
        limits=prefix,
        template=line[q1 + 1 : q2],
        handlers=line[q2 + 1 :].split(),
        qualifier=qualifier,
    )


def parse_csd_blocks(text: str) -> CsdFile:
    """Tokenize one .csd file into typed blocks (English variants only)."""
    blocks: List[CsdBlock] = []
    no_descriptions: List[Tuple[str, int]] = []
    include: Optional[str] = None
    cur: Optional[CsdBlock] = None
    expect_stats = False
    lang = "English"

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        inc = _INCLUDE_RE.match(line)
        if inc:
            include = inc.group(1)
            continue
        if line.startswith("no_description"):
            stat_id = line[len("no_description") :].strip()
            if stat_id:
                no_descriptions.append((stat_id, lineno))
            cur = None
            continue
        if line in _DESCRIPTION_HEADS or line.startswith("description "):
            cur = CsdBlock(stat_ids=[], source_line=lineno)
            blocks.append(cur)
            expect_stats = True
            lang = "English"
            continue
        if cur is None:
            continue  # no_identifiers and other top-level noise
        if expect_stats:
            m = _STATS_LINE_RE.match(line)
            if m:
                cur.stat_ids = m.group(2).split()
                expect_stats = False
            continue
        lm = _LANG_RE.match(line)
        if lm:
            lang = lm.group(1)
            if lang and lang not in cur.languages:
                cur.languages.append(lang)
            continue
        if lang != "English":
            continue
        variant = parse_variant_line(line)
        if variant is None:
            continue  # variant-count lines ("1", "4")
        if len(variant.limits) != len(cur.stat_ids):
            cur.malformed.append(line)
            continue
        cur.variants.append(variant)

    return CsdFile(include=include, blocks=blocks, no_descriptions=no_descriptions)


def _variant_record(v: CsdVariant) -> Dict[str, Any]:
    return {
        # Space-joined limit tokens: "#" for 1-stat blocks (v1-compatible),
        # "1|# #" for 2-stat blocks, etc.
        "range": " ".join(v.limits),
        "template": v.template,
        "handlers": v.handlers,
        # Added in the shared-parser refresh (additive fields):
        "ranges": v.limits,
        "qualifier": v.qualifier,
    }


def parse_csd(text: str, source_relpath: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse one .csd file's text content into JSON-ready dicts.

    Args:
        text: decoded contents of the .csd file (see read_csd_text).
        source_relpath: path string for caller bookkeeping (not returned).

    Returns:
        Tuple (descriptions, no_descriptions):
          descriptions    = [{stat_ids, primary_stat_id, variants,
                              primary_template, languages_available,
                              source_line}, ...]
          no_descriptions = [{stat_id, source_line}, ...]
        Both lists in source order. Each variant is
        {range, template, handlers, ranges, qualifier}.
    """
    return records_from_blocks(parse_csd_blocks(text))


def records_from_blocks(
    parsed: CsdFile,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """CsdFile -> (descriptions, no_descriptions) JSON dicts (see parse_csd)."""
    descriptions: List[Dict[str, Any]] = []
    for block in parsed.blocks:
        if not block.stat_ids:
            continue
        variants = [_variant_record(v) for v in block.variants]
        # Primary = first plain tooltip variant; table_only / gem_quality
        # phrasings only stand in when the block has nothing else.
        primary = next((v for v in block.variants if v.qualifier is None), None)
        if primary is None and block.variants:
            primary = block.variants[0]
        descriptions.append(
            {
                "stat_ids": block.stat_ids,
                "primary_stat_id": block.stat_ids[0],
                "variants": variants,
                "primary_template": primary.template if primary else None,
                "languages_available": block.languages,
                "source_line": block.source_line,
            }
        )
    no_descriptions = [{"stat_id": sid, "source_line": ln} for sid, ln in parsed.no_descriptions]
    return descriptions, no_descriptions
