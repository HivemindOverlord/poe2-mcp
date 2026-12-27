"""
Installed libraries that are older than requirements.txt allows.

pip checks this for a package install. With a git checkout, launch.py only looks whether a
library is there, so an old one that another program installed would stay unnoticed.

Standard library only: launch.py uses this before the server is imported.
"""

from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path
from typing import List, Tuple

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements.txt"


def _numbers(version: str) -> Tuple[int, ...]:
    """(1, 10, 0) for "1.10.0rc1"; trailing zeros do not count."""
    numbers = [int(n) for n in re.match(r"[\d.]*", version)[0].split(".") if n]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def outdated(file: Path = REQUIREMENTS) -> List[str]:
    """One line per library that is too old, e.g. "mcp 1.3.0 (1.10.0 or newer is needed)"."""
    try:
        lines = file.read_text(encoding="utf-8").splitlines()
    except OSError:  # a package install has no such file
        return []
    found = []
    for line in lines:
        needed = re.match(r"([\w.-]+)(?:\[[^]]*\])?>=([\d.]+)", line)
        if not needed:
            continue
        try:
            installed = metadata.version(needed[1])
        except metadata.PackageNotFoundError:
            continue
        if _numbers(installed) < _numbers(needed[2]):
            found.append(f"{needed[1]} {installed} ({needed[2]} or newer is needed)")
    return found
