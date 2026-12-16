"""
Engine-wide game constants (gameconstants.datc64, 1.0).

GGG keeps ailment durations, ailment chance multipliers, stun/freeze scaling,
deflection, culling thresholds and similar tuning numbers in one table of
(Id, Value, Divisor) rows. Calculators and knowledge entries should cite these
instead of hardcoding the numbers, so a patch that rebalances them only needs
a re-extraction.

Data: data/game/gameconstants/gameconstants.json, built by
scripts/extract_gameconstants_v1.py. Loaded lazily and cached.

    from src.data.game_constants import get_constant, get_scaled_constant

    get_scaled_constant("BasePoisonDuration")        # 4 (seconds)
    get_scaled_constant("MonsterAccuracyImprovement")  # 2.6 (260 / 100)
    get_constant("MonsterAccuracyImprovement")       # {"value": 260, "divisor": 100, "scaled": 2.6}
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Union

logger = logging.getLogger(__name__)

DEFAULT_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "game"
    / "gameconstants"
    / "gameconstants.json"
)

Number = Union[int, float]


class GameConstants:
    """Lookup of gameconstants rows by Id (exact, whitespace-stripped)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._loaded = False
        self._constants: Dict[str, Dict[str, Any]] = {}
        self._metadata: Dict[str, Any] = {}

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.path.exists():
            logger.info(f"GameConstants: {self.path} missing; no game constants")
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.error(f"GameConstants: failed to read {self.path}: {e}")
            return
        constants = data.get("constants")
        if isinstance(constants, dict):
            self._constants = {k: v for k, v in constants.items() if isinstance(v, dict)}
        self._metadata = data.get("metadata") or {}

    @property
    def available(self) -> bool:
        self._load()
        return bool(self._constants)

    @property
    def metadata(self) -> Dict[str, Any]:
        self._load()
        return dict(self._metadata)

    def ids(self) -> list:
        self._load()
        return list(self._constants)

    def get(self, constant_id: str, default: Any = None) -> Any:
        """Full row ``{"value", "divisor", "scaled"[, "raw_id"]}`` or ``default``."""
        self._load()
        if not constant_id:
            return default
        row = self._constants.get(constant_id.strip())
        return dict(row) if row is not None else default

    def scaled(self, constant_id: str, default: Optional[Number] = None) -> Optional[Number]:
        """Value / Divisor (divisor 0 treated as 1), or ``default`` if absent."""
        row = self.get(constant_id)
        if row is None:
            return default
        divisor = row.get("divisor") or 1
        result = row["value"] / divisor
        return int(result) if result == int(result) else result

    def raw(self, constant_id: str, default: Optional[int] = None) -> Optional[int]:
        """The unscaled integer Value column, or ``default`` if absent."""
        row = self.get(constant_id)
        return row["value"] if row is not None else default


_INSTANCE: Optional[GameConstants] = None


def get_game_constants() -> GameConstants:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = GameConstants()
    return _INSTANCE


def get_constant(constant_id: str, default: Any = None) -> Any:
    """Row dict for ``constant_id`` from the shipped dataset, else ``default``."""
    return get_game_constants().get(constant_id, default)


def get_scaled_constant(constant_id: str, default: Optional[Number] = None) -> Optional[Number]:
    """Value / Divisor for ``constant_id`` from the shipped dataset, else ``default``."""
    return get_game_constants().scaled(constant_id, default)
