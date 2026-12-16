"""Fold changelog fragments (changelog.d/*.md) into CHANGELOG.md.

Why: every PR used to add lines at the same spot in CHANGELOG.md's
"## Unreleased" section, so each merge left every other open PR in conflict.
A PR now adds its own new file, changelog.d/<PR number>.md, which cannot
conflict; this script merges the fragments when a release is cut.

Data flow: changelog.d/*.md (fragments, README.md excluded)
  -> parse "--- Category ---" sections and their "* " line items
  -> insert each item under the same category of the first "## Unreleased"
     section in CHANGELOG.md (creating the category in the standard order)
  -> write CHANGELOG.md and delete the folded fragments.

Usage:
  python scripts/build_changelog_v1.py            # fold and delete fragments
  python scripts/build_changelog_v1.py --check    # validate fragments only (CI)
  python scripts/build_changelog_v1.py --dry-run  # print the result, change nothing
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
FRAGMENT_DIR = ROOT / "changelog.d"
CHANGELOG = ROOT / "CHANGELOG.md"

# Standard order from the changelog format guide; other categories already used
# in CHANGELOG.md (Docker, Licensing...) are accepted and go after these.
STANDARD_ORDER = [
    "BREAKING CHANGES",
    "MCP Tools",
    "Calculators",
    "API",
    "Database",
    "Knowledge",
    "Infrastructure",
    "Bug Fixes",
    "Deprecated",
]
CATEGORY_RE = re.compile(r"^--- (.+?) ---\s*$")
UNRELEASED_RE = re.compile(r"^## Unreleased\s*$")


class FragmentError(ValueError):
    """A fragment that does not follow the changelog format."""


def fragment_paths(fragment_dir: Path = FRAGMENT_DIR) -> List[Path]:
    """Fragments sorted by name (numeric PR names sort numerically)."""
    paths = [p for p in fragment_dir.glob("*.md") if p.name.lower() != "readme.md"]
    return sorted(paths, key=lambda p: (0, int(p.stem), "") if p.stem.isdigit() else (1, 0, p.stem))


def parse_fragment(text: str, name: str = "fragment") -> Dict[str, List[str]]:
    """Return {category: [item lines]}; continuation lines ("  - ...") stay with their item."""
    sections: Dict[str, List[str]] = {}
    current = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not line.strip():
            continue
        match = CATEGORY_RE.match(line)
        if match:
            current = match.group(1).strip()
            sections.setdefault(current, [])
            continue
        if current is None:
            raise FragmentError(f"{name}:{number}: line before any '--- Category ---' header")
        if line.startswith("* "):
            sections[current].append(line)
        elif line.startswith("  ") and sections[current]:
            sections[current][-1] += "\n" + line
        else:
            raise FragmentError(f"{name}:{number}: expected '* item' or an indented continuation")
    if not any(sections.values()):
        raise FragmentError(f"{name}: no '* ' line items")
    return sections


def _unreleased_bounds(lines: List[str]) -> Tuple[int, int]:
    """(index of '## Unreleased', index of the next '## ' header or EOF)."""
    start = next((i for i, l in enumerate(lines) if UNRELEASED_RE.match(l)), None)
    if start is None:
        raise ValueError("CHANGELOG.md has no '## Unreleased' section")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return start, end


def _category_rank(name: str) -> int:
    return STANDARD_ORDER.index(name) if name in STANDARD_ORDER else len(STANDARD_ORDER)


def fold(changelog_text: str, fragments: List[Dict[str, List[str]]]) -> str:
    """Insert every fragment item into the Unreleased section of changelog_text."""
    lines = changelog_text.splitlines()
    start, end = _unreleased_bounds(lines)
    # Existing categories in the Unreleased section, in file order.
    order: List[str] = []
    body: Dict[str, List[str]] = {}
    preamble: List[str] = []
    current = None
    for line in lines[start + 1 : end]:
        match = CATEGORY_RE.match(line)
        if match:
            current = match.group(1).strip()
            if current not in body:
                order.append(current)
                body[current] = []
            continue
        if current is None:
            preamble.append(line)
        elif line.strip():
            body[current].append(line)
    for fragment in fragments:
        for category, items in fragment.items():
            if category not in body:
                # New category: place it by the standard order, after existing peers.
                rank = _category_rank(category)
                pos = next((i for i, c in enumerate(order) if _category_rank(c) > rank), len(order))
                order.insert(pos, category)
                body[category] = []
            for item in items:
                body[category].extend(item.split("\n"))
    section = ["## Unreleased"] + [l for l in preamble if l.strip()] + [""]
    for category in order:
        if body[category]:
            section += [f"--- {category} ---"] + body[category] + [""]
    out = lines[:start] + section + lines[end:]
    return "\n".join(out).rstrip("\n") + "\n"


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="validate fragments only")
    parser.add_argument("--dry-run", action="store_true", help="print the folded changelog")
    args = parser.parse_args(argv)
    paths = fragment_paths()
    try:
        fragments = [parse_fragment(p.read_text(encoding="utf-8"), p.name) for p in paths]
    except FragmentError as e:
        print(f"Invalid changelog fragment: {e}", file=sys.stderr)
        return 1
    if args.check:
        print(f"{len(paths)} changelog fragment(s) valid")
        return 0
    if not paths:
        print("No changelog fragments to fold")
        return 0
    result = fold(CHANGELOG.read_text(encoding="utf-8"), fragments)
    if args.dry_run:
        sys.stdout.buffer.write(result.encode("utf-8"))  # Windows consoles default to cp1252
        return 0
    CHANGELOG.write_text(result, encoding="utf-8")
    for p in paths:
        p.unlink()
    print(f"Folded {len(paths)} fragment(s) into CHANGELOG.md: {', '.join(p.name for p in paths)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
