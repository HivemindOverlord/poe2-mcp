"""
The pip wheel must ship data/game/**, the 1.0 canonical game data.

The data release zip (poe2-data.zip) only carries the files listed in
CANONICAL_FILES; everything else under data/game/ is git-tracked and reaches
.mcpb and Docker users through the repo. pyproject's package-data only listed
../data/*.json, so a pip install had no passive tree, gems, stats, stat
descriptions, ascendancies or keywords (#210).
"""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")  # Python 3.11+

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _package_data_patterns() -> list:
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["src"]
    # package-data paths are relative to src/; turn them into repo paths
    return [p.replace("../", "", 1) if p.startswith("../") else f"src/{p}" for p in patterns]


def _tracked_game_json() -> list:
    try:
        out = subprocess.check_output(["git", "ls-files", "data/game"], cwd=PROJECT_ROOT, text=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [line for line in out.splitlines() if line.endswith(".json")]


def _matches(path: str, pattern: str) -> bool:
    if "**/" in pattern:
        head, tail = pattern.split("**/", 1)
        return path.startswith(head) and fnmatch.fnmatch(path.rsplit("/", 1)[-1], tail)
    return fnmatch.fnmatch(path, pattern) and path.count("/") == pattern.count("/")


def test_every_tracked_game_json_is_packaged():
    patterns = _package_data_patterns()
    tracked = _tracked_game_json()
    assert tracked, "no git-tracked data/game JSON found"
    missing = [p for p in tracked if not any(_matches(p, pat) for pat in patterns)]
    assert not missing, f"not in the wheel: {missing[:5]}"


def test_setuptools_floor_supports_recursive_globs():
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requires = " ".join(config["build-system"]["requires"])
    assert "setuptools>=62.3" in requires
