#!/usr/bin/env python3
"""
Keyword popup extractor (1.0): the in-game hover definitions behind every
bracketed term in game text, e.g. "[Ward|Runic Ward]" or "[DualWield|Dual
Wield]".

These are GGG's own one-paragraph definitions ("Runic Ward is a last line of
protection...", "Dual Wielding does not confer any passive benefits...").
explain_mechanic shows them ahead of the hand-authored summaries.

Input:  data/extracted/data/balance/keywordpopups.datc64
Output: data/game/keywords/keywords.json

Layout (1.0, 1,171 rows x 72 bytes): @0 Id, @8 Term, @16 Definition (string
pointers relative to the 0xBB*8 data-section marker), @24 and @32 two more
strings that are almost always empty, then foreign keys. Rows with an empty
definition (260 in 1.0, mostly term aliases) and the "Test" row are skipped.
"""

from __future__ import annotations

import json
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "keywordpopups.datc64"
OUTPUT_FILE = PROJECT_ROOT / "data" / "game" / "keywords" / "keywords.json"

DAT_MAGIC = b"\xbb" * 8
ROW_SIZE = 72
# [Id|Shown text] -> Shown text ; [Id] -> Id
LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]|\[([^\]|]+)\]")


def read_utf16(raw: bytes, data_start: int, offset: int) -> str:
    """Read a NUL-terminated UTF-16LE string at data_start + offset."""
    start = end = data_start + offset
    if offset < 0 or start >= len(raw):
        return ""
    while end + 1 < len(raw) and raw[end : end + 2] != b"\x00\x00":
        end += 2
    return raw[start:end].decode("utf-16le", errors="replace")


def plain_text(definition: str) -> str:
    """Strip [Id|Text] link markup and CRLFs, keeping the shown text."""
    text = LINK_RE.sub(lambda m: m.group(2) or m.group(3), definition)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def linked_ids(definition: str) -> list:
    """Keyword ids this definition links to, in order, without repeats."""
    seen = []
    for m in LINK_RE.finditer(definition):
        kid = m.group(1) or m.group(3)
        if kid not in seen:
            seen.append(kid)
    return seen


def extract(source: Path) -> dict:
    raw = source.read_bytes()
    rows = struct.unpack("<I", raw[:4])[0]
    data_start = raw.find(DAT_MAGIC)
    if data_start < 0 or (data_start - 4) != rows * ROW_SIZE:
        raise ValueError(
            f"{source.name}: expected {rows} rows x {ROW_SIZE} bytes before the data "
            f"section, found {data_start - 4} bytes — the table layout changed"
        )

    keywords = []
    skipped_empty = 0
    for r in range(rows):
        row = raw[4 + ROW_SIZE * r : 4 + ROW_SIZE * (r + 1)]
        id_ptr, term_ptr, def_ptr = struct.unpack("<3Q", row[:24])
        kid = read_utf16(raw, data_start, id_ptr)
        term = read_utf16(raw, data_start, term_ptr)
        definition = read_utf16(raw, data_start, def_ptr)
        if kid == "Test" or not definition.strip():
            skipped_empty += 1
            continue
        keywords.append(
            {
                "id": kid,
                "term": term,
                "definition": plain_text(definition),
                "links": linked_ids(definition),
            }
        )

    return {
        "metadata": {
            "source": "keywordpopups.datc64",
            "patch_version": "1.0",
            "extractor": "scripts/extract_keyword_popups_v1.py",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "row_count": rows,
            "keyword_count": len(keywords),
            "skipped_empty_or_test": skipped_empty,
        },
        "keywords": keywords,
    }


def main() -> int:
    if not SOURCE.exists():
        print(f"Missing {SOURCE} — run the extraction pipeline first", file=sys.stderr)
        return 1
    result = extract(SOURCE)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    meta = result["metadata"]
    print(
        f"Wrote {meta['keyword_count']} keywords ({meta['skipped_empty_or_test']} skipped) to {OUTPUT_FILE}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
