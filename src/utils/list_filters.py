"""How the list tools match words, tags and damage types."""

from __future__ import annotations

import re
from typing import Iterable, List


def words_match(query: str, line: str) -> bool:
    """True when every word of ``query`` starts a word of ``line``, in any order.

    "_" counts as a space, so item text and stat ids are searched the same way.
    """
    query, line = query.lower(), line.lower()
    if query in line:
        return True
    spaced = line.replace("_", " ")
    words = query.replace("_", " ").split()
    return bool(words) and all(re.search(rf"(?<![a-z0-9]){re.escape(w)}", spaced) for w in words)


# Gems and skills use different words for the same tag.
_TAG_NAMES = {
    "aoe": "area",
    "channelling": "channel",
    "channeling": "channel",
    "chaining": "chains",
    "chain": "chains",
    "totem": "totemable",
    "curse": "appliescurse",
}


def plain_tag(tag: str) -> str:
    return _TAG_NAMES.get(tag.strip().lower(), tag.strip().lower())


def has_any_tag(tags: Iterable[str], wanted: Iterable[str]) -> bool:
    """True when one of the ``wanted`` tags is in ``tags``."""
    return not {plain_tag(t) for t in tags}.isdisjoint(plain_tag(t) for t in wanted)


def damage_elements(skill_types: Iterable[str], damage_types: Iterable[str]) -> List[str]:
    """Damage types a skill is tagged with or deals; weapon attacks count as physical."""
    found = {t.title() for t in (*skill_types, *damage_types)}
    order = ("Physical", "Fire", "Cold", "Lightning", "Chaos")
    elements = [e for e in order if e in found]
    return elements or (["Physical"] if "Attack" in found else [])
