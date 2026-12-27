"""Match typed names to the game's names.

Players and assistants leave out apostrophes, accents and hyphens, paste curly
quotes or double spaces, and misspell words. Data flow: tool arguments ->
``correct`` (same letters, one possible name: use the game's spelling) -> tool
-> ``suggest`` (the tool found nothing: list the closest names). A misspelled
word is never replaced silently, because the closest name can be another item.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Set, Tuple

logger = logging.getLogger(__name__)

_SUPPORT = " support"
# How alike two names must be to suggest one for the other (difflib ratio).
_MIN_SIMILARITY = 0.72

# Tool -> argument -> kind of name it takes.
NAME_ARGUMENTS: Dict[str, Dict[str, str]] = {
    "inspect_support_gem": {"support_name": "support"},
    "inspect_spell_gem": {"spell_name": "skill", "name": "skill", "gem_name": "skill"},
    "find_best_supports": {"skill_name": "skill"},
    "calculate_character_dps": {"spell_name": "skill"},
    "rank_damage_builds": {"skills": "skill"},
    "validate_support_combination": {
        "support_gems": "support",
        "support_gem_names": "support",
        "names": "support",
        "active_skill": "skill",
        "active_skills": "skill",
        "spell_name": "skill",
    },
    "inspect_keystone": {"keystone_name": "node", "name": "node"},
    "inspect_passive_node": {"node_name": "node"},
    "analyze_passive_tree": {"target_notable": "node"},
    "inspect_unique": {"unique_name": "unique", "name": "unique"},
    "inspect_base_item": {"item_name": "base"},
    "search_items": {"query": "item"},
    "get_mod_tiers": {"item_type": "base"},
    "get_available_mods": {"item_class": "base"},
    "search_mods_by_stat": {"item_class": "base"},
    "validate_item_mods": {"base_type": "base"},
    "explain_mechanic": {"mechanic_name": "mechanic"},
}

_FAILURE = re.compile(
    r"not found|not checked|\bno (?:\w+ ){0,3}(?:match|found)|unknown|could not resolve"
    r"|not in the built-in|not resolvable",
    re.IGNORECASE,
)


def name_key(name: str) -> str:
    """Letters and digits only, without accents: "Uul-Netol’s Kiss" -> "uul netols kiss"."""
    text = unicodedata.normalize("NFKD", str(name)).lower()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"['\u2018\u2019\u02bc`]", "", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _without_support(name: str) -> str:
    return name[: -len(_SUPPORT)] if name.lower().endswith(_SUPPORT) else name


class NameIndex:
    """The game's names of one kind."""

    def __init__(self, names: Iterable[str]):
        self._names: Set[str] = set()
        self._by_key: Dict[str, Set[str]] = {}
        for name in names:
            if not name or "DNT" in name or "UNUSED" in name:
                continue
            self._names.add(_without_support(name).lower())
            self._by_key.setdefault(name_key(_without_support(name)), set()).add(name)

    def __bool__(self) -> bool:
        return bool(self._names)

    def knows(self, typed: str) -> bool:
        return _without_support(typed.strip()).lower() in self._names

    def correct(self, typed: str) -> str:
        """The game's spelling when only punctuation, accents or spaces differ."""
        if typed == typed.strip() and self.knows(typed):
            return typed
        found = self._by_key.get(name_key(_without_support(typed.strip())), set())
        return next(iter(found)) if len(found) == 1 else typed

    def suggest(self, typed: str, count: int = 3) -> List[str]:
        """Closest names, best first; empty when nothing is close."""
        key = name_key(_without_support(typed.strip()))
        close = difflib.get_close_matches(key, self._by_key, n=count, cutoff=_MIN_SIMILARITY)
        return [min(self._by_key[k]) for k in close]


class NameMatcher:
    """Applies the indexes to tool arguments and tool replies."""

    def __init__(
        self,
        sources: Dict[str, Callable[[], Iterable[str]]],
        renamed_gems: Callable[[], Dict[str, List[str]]] = dict,
    ):
        """``renamed_gems``: older gem name in lower case -> today's names."""
        self._sources = sources
        self._read_renamed = renamed_gems
        self._renamed: Dict[str, List[str]] = {}
        self._indexes: Dict[str, NameIndex] = {}

    def index(self, kind: str) -> NameIndex:
        # An empty index is not kept: the data may still be loading.
        if not self._indexes.get(kind):
            try:
                self._indexes[kind] = NameIndex(self._sources[kind]())
            except (OSError, ValueError, KeyError) as e:
                logger.warning(f"No {kind} names for name matching: {e}")
                return NameIndex([])
        return self._indexes[kind]

    def correct(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Copy of ``arguments`` with the game's spelling of every name."""
        corrected = dict(arguments)
        for argument, kind in NAME_ARGUMENTS.get(tool, {}).items():
            value = arguments.get(argument)
            if kind == "mechanic":  # also takes stat ids and whole questions
                continue
            if isinstance(value, str) and value.strip():
                corrected[argument] = self.index(kind).correct(value)
            elif isinstance(value, list):
                fix = self.index(kind).correct
                corrected[argument] = [fix(v) if isinstance(v, str) else v for v in value]
        return corrected

    def _names_now(self, typed: str) -> List[str]:
        """Today's names of a gem that is typed by an older name."""
        if not self._renamed:
            try:
                self._renamed = {name_key(k): v for k, v in self._read_renamed().items()}
            except (OSError, ValueError, KeyError) as e:
                logger.warning(f"No older gem names: {e}")
        return self._renamed.get(name_key(_without_support(typed.strip())), [])

    def _renamed_gems(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, List[str]]:
        found = {}
        for argument, kind in NAME_ARGUMENTS[tool].items():
            value = arguments.get(argument)
            for typed in value if isinstance(value, list) else [value]:
                if kind in ("support", "skill") and isinstance(typed, str):
                    if not self.index(kind).knows(typed) and self._names_now(typed):
                        found[typed] = self._names_now(typed)
        return found

    def add_suggestions(self, tool: str, arguments: Dict[str, Any], reply: str) -> str:
        """``reply`` plus the closest names when it did not find one, else unchanged."""
        if tool not in NAME_ARGUMENTS:
            return reply
        renamed: Dict[str, List[str]] = {}
        if reply.startswith("{") or _FAILURE.search(reply):
            renamed = self._renamed_gems(tool, arguments)
        if renamed and not reply.startswith("{"):
            notes = (
                f"> **'{old}' is now called {' or '.join(now)}.**" for old, now in renamed.items()
            )
            reply = "\n".join(notes) + f"\n\n{reply}"
        if "Did you mean" in reply:
            return reply
        if reply.startswith("Invalid search"):  # a filter was wrong, not the name
            return reply
        if not reply.startswith("{") and not _FAILURE.search(reply):
            return reply
        found: List[Tuple[str, List[str]]] = []
        for argument, kind in NAME_ARGUMENTS[tool].items():
            value = arguments.get(argument)
            for typed in value if isinstance(value, list) else [value]:
                if not isinstance(typed, str) or not typed.strip():
                    continue
                if typed not in renamed and not self.index(kind).knows(typed):
                    close = self.index(kind).suggest(typed)
                    if close:
                        found.append((typed, close))
        if not found and not (renamed and reply.startswith("{")):
            return reply
        if reply.startswith("{"):
            try:
                data = json.loads(reply)
            except ValueError:
                return reply
            hints = {"now_called": renamed, "did_you_mean": dict(found)}
            hints = {key: value for key, value in hints.items() if value}
            return json.dumps({**hints, **data}, indent=2, ensure_ascii=False)
        lines = "".join(f"\nDid you mean, for '{t}': {', '.join(c)}?" for t, c in found)
        return f"{reply.rstrip()}\n{lines}\n"
