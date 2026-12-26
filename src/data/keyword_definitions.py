"""
In-game keyword definitions (keywordpopups.datc64, 1.0).

Every bracketed term in game text ("[Ward|Runic Ward]", "[DualWield|Dual
Wield]") opens one of these popups in the client. They are GGG's own
definitions, so explain_mechanic shows them ahead of the hand-authored
summaries in src/knowledge/poe2_mechanics.py.

Data: data/game/keywords/keywords.json, built by
scripts/extract_keyword_popups_v1.py. Loaded lazily and cached.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).parent.parent.parent / "data" / "game" / "keywords" / "keywords.json"


# Common player spellings -> keyword id. Only true synonyms.
ALIASES = {
    "armor": "Armour",
    "armorrating": "Armour",
    "crit": "Critical",
    "crits": "Critical",
    "criticalhit": "Critical",
    "criticalstrike": "Critical",
    "criticalstrikes": "Critical",
    "pin": "Pinned",
    "es": "EnergyShield",
    "aoe": "AoESkill",
    "dualwield": "DualWield",
}


def _norm(text: str) -> str:
    """Lowercase and drop spaces, hyphens and underscores: "Dual Wield" == "DualWield"."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _variants(text: str) -> List[str]:
    """The normalized query plus simple singular forms ("swords" -> "sword")."""
    n = _norm(text)
    out = [n]
    if n.endswith("ies") and len(n) > 4:
        out.append(n[:-3] + "y")
    if n.endswith("es") and len(n) > 3:
        out.append(n[:-2])
    if n.endswith("s") and len(n) > 3:
        out.append(n[:-1])
    if n.endswith("ing") and len(n) > 5:
        out.append(n[:-3])
    return out


class KeywordDefinitions:
    """Exact lookup of keyword popups by id or term (case/spacing-insensitive)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_PATH
        self._loaded = False
        self._load_lock = threading.Lock()
        self._by_key: Dict[str, Dict[str, Any]] = {}
        self._by_id: Dict[str, Dict[str, Any]] = {}

    def _load(self) -> None:
        if self._loaded:
            return
        # _loaded is set last, so another thread waits instead of seeing no data.
        with self._load_lock:
            if self._loaded:
                return
            try:
                self._read_file()
            finally:
                self._loaded = True

    def _read_file(self) -> None:
        if not self.path.exists():
            logger.info(f"KeywordDefinitions: {self.path} missing; no in-game definitions")
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.error(f"KeywordDefinitions: failed to read {self.path}: {e}")
            return
        for kw in data.get("keywords") or []:
            if not isinstance(kw, dict) or not kw.get("definition"):
                continue
            self._by_id[kw["id"]] = kw
            # Ids are unique; terms are not (a few repeat). First row wins for
            # a term, but an id match always beats a term match.
            for key in (_norm(kw["id"]), _norm(kw.get("term") or "")):
                if key and key not in self._by_key:
                    self._by_key[key] = kw
        # Re-assert ids so no term can shadow another keyword's id.
        for kid, kw in self._by_id.items():
            self._by_key[_norm(kid)] = kw

    @property
    def terms(self) -> List[str]:
        """The words players see, for suggestions."""
        self._load()
        return [kw["term"] for kw in self._by_id.values() if kw.get("term")]

    @property
    def available(self) -> bool:
        self._load()
        return bool(self._by_id)

    def find(self, query: str) -> Optional[Dict[str, Any]]:
        """Return the keyword whose id or term matches ``query``, else None."""
        self._load()
        if not query or not query.strip():
            return None
        for key in _variants(query):
            hit = self._by_key.get(key)
            if hit:
                return hit
        alias = ALIASES.get(_norm(query))
        if alias:
            return self._by_id.get(alias)
        return None

    def get_by_id(self, keyword_id: str) -> Optional[Dict[str, Any]]:
        self._load()
        return self._by_id.get(keyword_id)

    def format(self, keyword: Dict[str, Any], max_links: int = 8) -> str:
        """Markdown block: the in-game definition plus the terms it links to."""
        lines = [
            f"## In-game definition: {keyword.get('term') or keyword['id']}",
            "",
            "> " + keyword["definition"].replace("\n", "\n> "),
            "",
        ]
        linked = [
            self._by_id[k].get("term") or k
            for k in keyword.get("links") or []
            if k in self._by_id and k != keyword["id"]
        ]
        if linked:
            lines.append("Related terms: " + ", ".join(linked[:max_links]))
            lines.append("")
        lines.append("*Source: keywordpopups.datc64 (game-shipped text, patch 1.0).*")
        lines.append("")
        return "\n".join(lines)


_INSTANCE: Optional[KeywordDefinitions] = None


def get_keyword_definitions() -> KeywordDefinitions:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = KeywordDefinitions()
    return _INSTANCE
