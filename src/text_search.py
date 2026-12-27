"""
Lightweight text-search helpers shared across MCP handlers.

Kept in its own module (no heavy imports) so test files can pull these
helpers without triggering full mcp_server initialization.
"""

from __future__ import annotations

import difflib
import re
from typing import Callable, Dict, Iterable, List, Sequence, Tuple, TypeVar

T = TypeVar("T")


def did_you_mean(query: str, candidates: Iterable[str], k: int = 5) -> List[str]:
    """Return up to k 'did you mean' suggestions from a list of candidate names.

    Combines two signals:
      - Case-insensitive substring matches (prefix and contained).
      - difflib.get_close_matches fuzzy matches (catches typos).

    The merge preserves order: substring matches first (most likely intent),
    then fuzzy matches that aren't already in the substring list. Deduplicated
    case-insensitively while preserving the original casing of each name.

    Args:
        query: The user's input string. Stripped + lowercased internally.
        candidates: Iterable of candidate name strings. Falsy entries skipped.
        k: Max number of suggestions to return.

    Returns:
        List of up to k candidate names, in relevance order. Empty if no
        candidates pass either matcher.

    Notes:
        - 0.4 fuzzy cutoff was chosen empirically: low enough to catch typos
          like "Avatar of Fire" -> "Avatar of Flame", high enough to not
          surface unrelated words.
        - Used by the P2 inspect_* handlers (#115). Generic enough to apply
          to any name-list lookup that wants suggestions on misses.
    """
    q = (query or "").strip().lower()
    if not q:
        return []

    pool = [c for c in candidates if c]
    pool_lower = [c.lower() for c in pool]

    seen = set()
    out: List[str] = []

    # Substring matches: prefix first, then contained.
    prefix = [pool[i] for i, c in enumerate(pool_lower) if c.startswith(q)]
    contained = [pool[i] for i, c in enumerate(pool_lower) if q in c and not c.startswith(q)]
    for name in prefix + contained:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            out.append(name)
            if len(out) >= k:
                return out

    # Fuzzy match for typo recovery — only fill remaining slots.
    remaining = k - len(out)
    if remaining > 0:
        fuzzy = difflib.get_close_matches(q, pool_lower, n=remaining * 2, cutoff=0.4)
        for f in fuzzy:
            for i, c in enumerate(pool_lower):
                if c == f:
                    name = pool[i]
                    if name.lower() not in seen:
                        seen.add(name.lower())
                        out.append(name)
                        if len(out) >= k:
                            return out
                    break
    return out


def abbreviated(query: str, names: Dict[str, List[str]]) -> List[str]:
    """Names a player shortened: "conc effect" -> what Concentrated Effect is called now.

    ``names`` maps every name, old ones included, to the names to suggest for it. Each word
    of the query has to start a word of the name, in the same order.
    """
    words = [re.escape(word) for word in query.lower().split()]
    if not words:
        return []
    shortened = re.compile(r"\b" + r"\w*\b.*?\b".join(words))
    hits = [(len(name), shown) for name, shown in names.items() if shortened.search(name.lower())]
    ordered = [name for _, shown in sorted(hits) for name in shown]
    return list(dict.fromkeys(ordered))


def rank_name_matches(
    query: str,
    items: Sequence[T],
    name_of: Callable[[T], str],
    ids_of: Callable[[T], Iterable[str]] = lambda _item: (),
) -> List[Tuple[T, bool]]:
    """Rank records by how well their name/ids match ``query``.

    Returns ``(item, is_exact)`` pairs, best first:
      1. Exact (case-insensitive) match on the display name.
      2. Exact match on any id.
      3. Substring hits on name or id, ranked so a whole-word name hit
         beats a mid-word hit, a prefix beats a later position, and a
         shorter name beats a longer one.

    Exists because several inspect_* handlers took the FIRST substring hit
    in file order, so "Sunder" resolved to "Elemental Sundering" and
    "Parry" to "Arcane Parry" even though exact-name gems exist.
    """
    q = (query or "").strip().lower()
    if not q:
        return []

    exact_name: List[Tuple[T, bool]] = []
    exact_id: List[Tuple[T, bool]] = []
    partial: List[Tuple[Tuple[int, int, int], int, T]] = []
    word_re = re.compile(rf"(?<![a-z0-9]){re.escape(q)}(?![a-z0-9])")

    for order, item in enumerate(items):
        name = (name_of(item) or "").lower()
        ids = [i.lower() for i in ids_of(item) if i]
        if name == q:
            exact_name.append((item, True))
        elif q in ids:
            exact_id.append((item, True))
        elif q in name or any(q in i for i in ids):
            if q in name:
                key = (0 if word_re.search(name) else 1, name.find(q), len(name))
            else:
                key = (2, 0, len(name))
            partial.append((key, order, item))

    partial.sort(key=lambda t: (t[0], t[1]))
    return exact_name + exact_id + [(item, False) for _k, _o, item in partial]
