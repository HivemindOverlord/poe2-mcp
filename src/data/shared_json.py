"""One copy in memory of the large game data files that several modules read.

Data flow: data/game/*.json -> load_shared_json -> item_mod_rules, weapon_crafter, v2_spell_db,
v2_support_optimizer, gem_synergy_calculator.
"""

from __future__ import annotations

import json
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

_LOCK = threading.Lock()


@lru_cache(maxsize=4)
def _load(path: str, _mtime_ns: int) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_shared_json(path: Path) -> Dict[str, Any]:
    """The parsed file, re-read only when it changes on disk.

    Callers share one object and must not modify it. Raises OSError or JSONDecodeError.
    """
    with _LOCK:  # two threads asking at once must not both parse 20 MB
        return _load(str(Path(path).resolve()), Path(path).stat().st_mtime_ns)
