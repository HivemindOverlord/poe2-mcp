"""
Find the game terms a player's question is about.

explain_mechanic looks terms up by name, so "how does armour work" matched
nothing and fell through to a ranking of unrelated stats. This picks "armour"
out of the question; the handler then answers it like a direct lookup.
"""

from __future__ import annotations

import re
from typing import Callable, List

# A query is treated as a question only if it starts like one or ends in "?".
# Plain searches ("ignite proliferation", a stat_id) must keep their own path.
_QUESTION_START = re.compile(
    r"^(how|what|whats|why|when|where|which|who|is|are|does|do|did|can|could|should|will|would"
    r"|explain|describe|define|tell me|show me|help me)\b"
)

# Everyday words that are also game terms or word forms of one. They never
# count as the topic on their own, but may be part of a longer term.
_FILLER = frozenset(
    """a about all am an and any are as at be been best better between but by calculate calculated
    can cause change compare could deal deals define describe did difference do does doing effect
    effects else enemies enemy explain for from game gain get gets getting give gives good had has
    have help how i if important in increase increased into is it its long make makes many me mean
    means mechanic mechanics more most much my need negative of on one or other over player should
    show so some tell than that the their them there these they thing this to too two up use used
    using value vs was way what whats when where which who why will with work working works worth
    would you your""".split()
)

_MAX_TERM_WORDS = 4


def is_question(query: str) -> bool:
    """True when the query is phrased as a question or a request to explain."""
    q = query.lower().replace("'", "").replace("\u2019", "").strip()
    return len(q.split()) > 1 and (q.endswith("?") or bool(_QUESTION_START.match(q)))


def find_topics(
    question: str, is_known: Callable[[str], bool], limit: int = 3, any_text: bool = False
) -> List[str]:
    """Known terms in ``question``, in order; [] if it is not a question.

    Longer terms win: "energy shield" is found before "shield" is tried, and
    its words are not matched again.

    Args:
        question: The raw query.
        is_known: Whether a phrase has an entry of its own.
        limit: Most terms to return.
        any_text: Look for terms in text that is not a question too.
    """
    if not any_text and not is_question(question):
        return []
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.sub(r"['\u2019]", "", question.lower()))
    taken = [False] * len(words)
    found = {}
    for size in range(min(_MAX_TERM_WORDS, len(words)), 0, -1):
        for start in range(len(words) - size + 1):
            span = range(start, start + size)
            # A term neither starts nor ends in filler ("ignite and", "a mark").
            if any(taken[i] for i in span) or {words[start], words[span[-1]]} & _FILLER:
                continue
            phrase = " ".join(words[i] for i in span)
            if is_known(phrase):
                found[start] = phrase
                for i in span:
                    taken[i] = True
    topics = [found[start] for start in sorted(found)]
    return list(dict.fromkeys(topics))[:limit]
