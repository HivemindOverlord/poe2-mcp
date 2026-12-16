"""
Elemental resistance penalty by area level (resistancepenaltyperarealevel.datc64, 1.0).

The game lowers the player's Fire, Cold and Lightning resistances as area level
rises; chaos resistance is not lowered. In 1.0 the penalty is 0% up to area
level 15 and reaches -60% at area level 65 (maps).

Data: data/game/resistance_penalty/resistance_penalty.json, built by
scripts/extract_resistance_penalty_v1.py. Loaded once and cached.

Data flow: JSON -> _load() -> {area_level: penalty} + step list ->
get_resistance_penalty() / penalty_steps() / describe_penalty_steps(), used by
the knowledge base text and validate_build_constraints.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_PATH = (
    Path(__file__).parent.parent.parent
    / "data"
    / "game"
    / "resistance_penalty"
    / "resistance_penalty.json"
)


def _from_json(path: Path) -> Tuple[Dict[int, int], List[Dict[str, int]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    by_level = {int(level): int(penalty) for level, penalty in data["by_area_level"].items()}
    if not by_level:
        raise ValueError(f"{path} has no rows")
    steps = [
        {"from_area_level": int(s["from_area_level"]), "penalty": int(s["penalty"])}
        for s in data.get("steps") or []
    ]
    if not steps:
        for level in sorted(by_level):
            if not steps or steps[-1]["penalty"] != by_level[level]:
                steps.append({"from_area_level": level, "penalty": by_level[level]})
    return by_level, steps


@lru_cache(maxsize=4)
def _load(path_str: str) -> Tuple[Dict[int, int], List[Dict[str, int]]]:
    return _from_json(Path(path_str))


def _table(path: Optional[Path] = None) -> Tuple[Dict[int, int], List[Dict[str, int]]]:
    return _load(str(Path(path) if path else DEFAULT_PATH))


def penalty_steps(path: Optional[Path] = None) -> List[Dict[str, int]]:
    """Levels where the penalty changes: [{"from_area_level": 16, "penalty": -10}, ...]."""
    return [dict(step) for step in _table(path)[1]]


def endgame_area_level(path: Optional[Path] = None) -> int:
    """First area level of the final (maximum) penalty step: 65 in 1.0."""
    return _table(path)[1][-1]["from_area_level"]


def get_resistance_penalty(area_level: Optional[int] = None, path: Optional[Path] = None) -> int:
    """
    Elemental resistance penalty (percent, 0 or negative) at an area level.

    area_level None means endgame (maps). Levels outside the table clamp to its
    first/last row, so area level 100+ returns the endgame value.
    """
    by_level, steps = _table(path)
    if area_level is None:
        return steps[-1]["penalty"]
    level = max(min(int(area_level), max(by_level)), min(by_level))
    if level in by_level:
        return by_level[level]
    # Gap in the table (not the case in 1.0): use the step in force.
    penalty = steps[0]["penalty"]
    for step in steps:
        if step["from_area_level"] <= level:
            penalty = step["penalty"]
    return penalty


def describe_penalty_steps(path: Optional[Path] = None) -> str:
    """One-line summary, e.g. "0% at area level 1-15, -10% at 16-32, ..., -60% from 65"."""
    steps = _table(path)[1]
    parts = []
    for i, step in enumerate(steps):
        start = step["from_area_level"]
        if i + 1 < len(steps):
            end = steps[i + 1]["from_area_level"] - 1
            span = f"{start}" if end == start else f"{start}-{end}"
            parts.append(f"{step['penalty']}% at area level {span}")
        else:
            parts.append(f"{step['penalty']}% from area level {start}")
    return ", ".join(parts)
