"""Catch options a tool does not have, which were ignored without a word.

A client asking list_all_spells for ``element: "fire"`` got all spells and took
them for fire spells. Data flow: arguments -> ``rename_options`` (another tool's
word for the same option) -> tool -> ``add_note`` (names what was not used).
"""

from __future__ import annotations

import difflib
import json
from typing import Any, Dict, Iterable, List, Tuple

# The tools' own words for the same thing.
_SAME_MEANING = (
    ("item_class", "item_type", "base_type", "filter_type", "filter_class", "slot"),
    ("filter_stat", "stat_keyword", "stat", "keyword"),
    ("filter_name", "name"),
)

# Options that handlers read but the definitions leave out.
_UNLISTED: Dict[str, Tuple[str, ...]] = {
    "analyze_character": ("include_recommendations",),
    "compare_to_top_players": ("min_level",),
    "find_best_supports": ("spell_name",),
    "list_all_supports": ("format", "detail", "min_spirit"),
    "list_all_spells": ("format", "detail"),
    "list_all_keystones": ("format", "detail"),
    "list_all_mods": ("format", "detail"),
    "search_mods_by_stat": ("keyword", "query"),
    "validate_item_mods": ("item_class",),
}

_TYPES = ("fire", "cold", "lightning", "chaos", "physical")
_NUMBERS_BY_TYPE = frozenset(_TYPES)

# (tool, option) -> keys that option takes, for options that are objects.
_KEYS: Dict[Tuple[str, str], frozenset] = {
    ("calculate_character_dps", "added_damage"): _NUMBERS_BY_TYPE,
    ("calculate_character_dps", "enemy"): frozenset(
        [f"{t}_resistance" for t in _TYPES]
        + [f"{t}_{kind}" for t in _TYPES[:3] for kind in ("exposure", "penetration")]
        + ["is_shocked"]
    ),
    ("find_best_supports", "enemy_resistance"): _NUMBERS_BY_TYPE,
    ("rank_damage_builds", "enemy_resistance"): _NUMBERS_BY_TYPE,
    ("search_items", "filters"): frozenset(("item_class", "rarity", "slot")),
}


def _fits(value: Any, schema: Dict[str, Any]) -> bool:
    kinds = {"string": str, "array": list, "integer": int, "number": (int, float), "boolean": bool}
    kind = kinds.get(schema.get("type", ""))
    return kind is not None and isinstance(value, kind)


def _synonym(name: str, properties: Dict[str, Any], arguments: Dict[str, Any]) -> str:
    """The tool's own name for ``name``, or "" when it has none that is free."""
    candidates = [f"filter_{name}"]
    for group in _SAME_MEANING:
        if name in group:
            candidates += [other for other in group if other != name]
    return next((c for c in candidates if c in properties and c not in arguments), "")


def _holder(tool: str, name: str) -> str:
    """The object option of ``tool`` that takes ``name`` as a key, or ""."""
    return next((o for (t, o), keys in _KEYS.items() if t == tool and name in keys), "")


def rename_options(
    tool: str, arguments: Dict[str, Any], properties: Dict[str, Any]
) -> Dict[str, Any]:
    """Copy of ``arguments`` with other tools' option names turned into this tool's."""
    renamed = dict(arguments)
    for name, value in arguments.items():
        if name in properties or name in _UNLISTED.get(tool, ()):
            continue
        target = _synonym(name, properties, renamed)
        holder = _holder(tool, name)
        if holder and isinstance(renamed.get(holder, {}), dict):  # {"filters": {...}}
            del renamed[name]
            renamed[holder] = {name: value, **renamed.get(holder, {})}
            continue
        if not target:
            continue
        if properties[target].get("type") == "array" and isinstance(value, str):
            value = [value]
        if _fits(value, properties[target]):
            del renamed[name]
            renamed[target] = value
    return renamed


def _closest(name: str, known: Iterable[str]) -> str:
    known = sorted(known)
    inside = [k for k in known if name in k or k in name]
    close = difflib.get_close_matches(name, known, n=3, cutoff=0.6) or inside[:3]
    return f" Did you mean {' or '.join(f'`{c}`' for c in close)}?" if close else ""


def unused_options(tool: str, arguments: Dict[str, Any], properties: Dict[str, Any]) -> List[str]:
    """One sentence per option or key the tool does not have."""
    notes = []
    for name, value in arguments.items():
        if name not in properties:
            if name in _UNLISTED.get(tool, ()):
                continue
            hint = _closest(name, properties)
            notes.append(f"`{name}` is not an option of this tool and was not used.{hint}")
            continue
        keys = _KEYS.get((tool, name))
        if keys and isinstance(value, dict):
            for key in value:
                if str(key).lower() not in keys:
                    hint = _closest(str(key).lower(), keys)
                    notes.append(f"`{name}` has no key `{key}`; it was not used.{hint}")
    return notes


def add_note(reply: str, notes: List[str]) -> str:
    """``reply`` with the notes first, still valid JSON when it was JSON."""
    if not notes:
        return reply
    if reply.startswith("{"):
        try:
            data = {"options_not_used": notes, **json.loads(reply)}
            return json.dumps(data, indent=2, ensure_ascii=False)
        except ValueError:
            pass
    return "".join(f"> **Not used**: {note}\n" for note in notes) + "\n" + reply
