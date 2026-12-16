#!/usr/bin/env python3
"""Collect unique-item text observed on live 1.0 items into a staleness reference.

Why: the unique -> mod-id membership in data/game/uniques/uniques.json comes
from PoB Export lists (the client does not ship it), and some of those lists
lag the live game (Doedre's Tenure, Coward's Legacy ...). Items exported from
the live game in Path of Building build XML carry the real tooltip text, so
they are the best available check on that membership.

Input:  a directory of decoded PoB build XML files (``<PathOfBuilding2>`` with
        ``<Items><Item>`` children whose text is the item tooltip).
Output: data/game/uniques/live_item_observations.json

Privacy: only unique-item tooltip text is kept: name, base type and mod lines.
Character names, account names, import codes, item ids ("Unique ID: ...") and
per-build data are never read into the output. Observations are aggregated
per unique, so nothing links a line back to a build.

Data flow:
  builds/*.xml --(Item text, Rarity: UNIQUE)--> per-unique line counts
    --> live_item_observations.json --> scripts/extract_uniques_data.py
        (possibly_stale flags, bases for uniques without membership)

Usage:
  python scripts/collect_unique_live_text_v1.py --builds DIR [--out PATH] [--label TEXT]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_OUT = BASE_DIR / "data" / "game" / "uniques" / "live_item_observations.json"

# Base-type prefixes the live game adds to an upgraded unique's base
# (Verisium Anvil runeforging). Stripped so the base matches base_items.json.
BASE_PREFIXES = ("Runemastered ", "Runeforged ")

# Line markers that are not part of the unique's own mod pool.
_SKIP_TAGS = ("{enchant}", "{rune}", "{crafted}", "{implicit}{enchant}")
_TAG = re.compile(r"\{[^}]*\}")
# Item state lines that are not mods.
_STATE_LINES = {
    "corrupted",
    "twice corrupted",
    "mirrored",
    "sanctified",
    "unmodifiable",
    "split",
    "fractured item",
}


def strip_base_prefix(base: str) -> tuple[str, Optional[str]]:
    """'Runeforged Composite Bow' -> ('Composite Bow', 'Runeforged')."""
    for prefix in BASE_PREFIXES:
        if base.startswith(prefix):
            return base[len(prefix) :], prefix.strip()
    return base, None


def parse_unique_item(text: str) -> Optional[Dict[str, Any]]:
    """One PoB item tooltip -> {name, base, base_prefix, implicit, explicit, corrupted}.

    Returns None for non-unique items. Property lines before ``Implicits: N``
    (item level, sockets, Unique ID ...) are skipped; the ``N`` lines after it
    are implicits, the rest explicits. Enchant/rune/crafted lines are dropped.
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 3 or lines[0].upper() != "RARITY: UNIQUE":
        return None
    name, (base, prefix) = lines[1], strip_base_prefix(lines[2])
    implicit: List[str] = []
    explicit: List[str] = []
    corrupted = False
    implicit_left: Optional[int] = None
    for ln in lines[3:]:
        if implicit_left is None:
            m = re.match(r"^Implicits:\s*(\d+)$", ln)
            if m:
                implicit_left = int(m.group(1))
            continue
        is_implicit = implicit_left > 0
        if is_implicit:
            implicit_left -= 1
        low = ln.lower()
        if any(low.startswith(tag) for tag in _SKIP_TAGS):
            continue
        body = _TAG.sub("", ln).strip()
        if not body:
            continue
        if body.lower() in _STATE_LINES:
            corrupted = corrupted or "corrupted" in body.lower()
            continue
        (implicit if is_implicit else explicit).append(body)
    return {
        "name": name,
        "base": base,
        "base_prefix": prefix,
        "implicit": implicit,
        "explicit": explicit,
        "corrupted": corrupted,
    }


def iter_unique_items(xml_path: Path):
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError as e:
        print(f"[warn] {xml_path.name}: unparseable XML ({e})", file=sys.stderr)
        return
    for item in root.iter("Item"):
        parsed = parse_unique_item(item.text or "")
        if parsed:
            yield parsed


def collect(xml_paths: List[Path]) -> Dict[str, Dict[str, Any]]:
    """Aggregate unique observations across builds (no per-build data kept)."""
    agg: Dict[str, Dict[str, Any]] = {}
    lines: Dict[str, Dict[str, Counter]] = defaultdict(
        lambda: {"implicit": Counter(), "explicit": Counter()}
    )
    for path in xml_paths:
        for it in iter_unique_items(path):
            rec = agg.setdefault(
                it["name"],
                {"observations": 0, "corrupted": 0, "bases": Counter(), "base_prefixes": Counter()},
            )
            rec["observations"] += 1
            rec["corrupted"] += int(it["corrupted"])
            rec["bases"][it["base"]] += 1
            if it["base_prefix"]:
                rec["base_prefixes"][it["base_prefix"]] += 1
            # Implicits of corrupted items may be corruption outcomes, not the unique's own.
            if not it["corrupted"]:
                lines[it["name"]]["implicit"].update(set(it["implicit"]))
            lines[it["name"]]["explicit"].update(set(it["explicit"]))
    out: Dict[str, Dict[str, Any]] = {}
    for name in sorted(agg, key=str.lower):
        rec = agg[name]
        out[name] = {
            "observations": rec["observations"],
            "corrupted_observations": rec["corrupted"],
            "base": rec["bases"].most_common(1)[0][0],
            "bases": dict(rec["bases"]),
            "base_prefixes": dict(rec["base_prefixes"]),
            "implicit_lines": [
                {"text": t, "seen": n} for t, n in sorted(lines[name]["implicit"].items())
            ],
            "explicit_lines": [
                {"text": t, "seen": n} for t, n in sorted(lines[name]["explicit"].items())
            ],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--builds", type=Path, required=True, help="directory of PoB build XML")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument(
        "--label",
        default="live 1.0 builds measured in Path of Building",
        help="human description of the build sample (no names/codes)",
    )
    args = ap.parse_args()
    xml_paths = sorted(args.builds.glob("*.xml"))
    if not xml_paths:
        print(f"no *.xml under {args.builds}", file=sys.stderr)
        return 1
    uniques = collect(xml_paths)
    payload = {
        "_meta": {
            "description": "Unique tooltip text observed on items exported from the live game "
            "(PoB build XML). Reference for staleness checks only: never merged into mod text.",
            "sample": args.label,
            "builds": len(xml_paths),
            "unique_items": sum(u["observations"] for u in uniques.values()),
            "distinct_uniques": len(uniques),
            "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "privacy": "only unique name, base and mod lines; no character/account names, "
            "import codes or item ids; aggregated per unique",
            "collector": "scripts/collect_unique_live_text_v1.py",
            "base_prefixes_stripped": [p.strip() for p in BASE_PREFIXES],
            "skipped_lines": "enchant/rune/crafted lines, item-state lines (Corrupted...), "
            "and implicits of corrupted items",
        },
        "uniques": uniques,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"{payload['_meta']['unique_items']} unique items, {len(uniques)} distinct "
        f"from {len(xml_paths)} builds -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
