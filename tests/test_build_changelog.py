"""Tests for scripts/build_changelog_v1.py (changelog fragment folding)."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "build_changelog_v1.py"
spec = importlib.util.spec_from_file_location("build_changelog_v1", SCRIPT)
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)

CHANGELOG = """# Changelog

Intro.

---

## Unreleased

--- MCP Tools ---
* Existing tool line

--- Bug Fixes ---
* Existing fix

## Version 1.1.1 (2026-12-12)

--- MCP Tools ---
* Old line
"""


def test_parse_fragment_with_continuation():
    frag = bc.parse_fragment(
        "--- MCP Tools ---\n* Add 2 tools (#1):\n  - `a` - one\n  - `b` - two\n\n--- Database ---\n* Add x\n"
    )
    assert frag["MCP Tools"] == ["* Add 2 tools (#1):\n  - `a` - one\n  - `b` - two"]
    assert frag["Database"] == ["* Add x"]


@pytest.mark.parametrize(
    "text",
    ["* item before header\n", "--- MCP Tools ---\nplain text\n", "--- MCP Tools ---\n"],
)
def test_parse_fragment_rejects_bad_format(text):
    with pytest.raises(bc.FragmentError):
        bc.parse_fragment(text)


def test_fold_appends_to_existing_and_creates_category_in_order():
    frags = [
        bc.parse_fragment("--- MCP Tools ---\n* New tool (#246)\n"),
        bc.parse_fragment(
            "--- Database ---\n* New data (#247)\n\n--- Bug Fixes ---\n* New fix (#247)\n"
        ),
    ]
    out = bc.fold(CHANGELOG, frags)
    unreleased = out.split("## Unreleased")[1].split("## Version")[0]
    assert unreleased.index("* Existing tool line") < unreleased.index("* New tool (#246)")
    # Database sits between MCP Tools and Bug Fixes (standard order)
    assert unreleased.index("--- MCP Tools ---") < unreleased.index("--- Database ---")
    assert unreleased.index("--- Database ---") < unreleased.index("--- Bug Fixes ---")
    assert unreleased.index("* Existing fix") < unreleased.index("* New fix (#247)")
    # Released sections untouched
    assert (
        out.split("## Version 1.1.1 (2026-12-12)")[1]
        == CHANGELOG.split("## Version 1.1.1 (2026-12-12)")[1]
    )
    assert out.startswith("# Changelog\n\nIntro.\n\n---\n\n## Unreleased\n")


def test_fold_requires_unreleased_section():
    with pytest.raises(ValueError):
        bc.fold("# Changelog\n\n## Version 1.0\n", [bc.parse_fragment("--- API ---\n* x\n")])


def test_fragment_paths_sort_numerically_and_skip_readme(tmp_path):
    for name in ["README.md", "248.md", "31.md", "my-branch.md", "notes.txt"]:
        (tmp_path / name).write_text("--- API ---\n* x\n", encoding="utf-8")
    assert [p.name for p in bc.fragment_paths(tmp_path)] == ["31.md", "248.md", "my-branch.md"]


def test_repository_fragments_are_valid():
    for path in bc.fragment_paths():
        bc.parse_fragment(path.read_text(encoding="utf-8"), path.name)
