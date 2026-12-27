"""How well a line of game text answers a player's question about a stat.

"cold penetration" has to find "Damage Penetrates 6% Cold Resistance", and "maximum life"
should list "+(10-19) to maximum Life" before "Enemies explode for a tenth of their maximum Life".
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Callable, FrozenSet, Iterable, List, Optional, Tuple, TypeVar

Item = TypeVar("Item")

NUMBER = re.compile(r"\((-?[\d.]+)-(-?[\d.]+)\)|(-?\d+(?:\.\d+)?)")

_WORD = re.compile(r"[a-z]+")
_NEGATIVE = re.compile(r"(?:^|\s)-\(?\d")  # "-(15-10)% to Cold Resistance"
_ENDINGS = ("ions", "ion", "ing", "es", "ed", "s", "e", "y")
_SHORT_FORMS = {
    "armor": "armour",
    "aoe": "area of effect",
    "crit": "critical",
    "crits": "critical",
    "dmg": "damage",
    "es": "energy shield",
    "hp": "life",
    "movespeed": "movement speed",
    "pen": "penetration",
    "regen": "regeneration",
    "res": "resistance",
    "resist": "resistance",
    "resists": "resistance",
}
_IGNORED = frozenset(
    "a an and are can do does for from get gives give grants grant have has how i in is it "
    "me my of on source sources stat the to what where which with you your".split()
)


def stem(word: str) -> str:
    """'penetration' and 'penetrates' -> 'penetrat'."""
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= (3 if ending == "s" else 4):
            return word[: -len(ending)]
    return word


def stems(text: str) -> List[str]:
    """Stems of the words that carry meaning, in order."""
    words: List[str] = []
    for word in _WORD.findall(text.lower()):
        words += _SHORT_FORMS.get(word, word).split()
    return [stem(word) for word in words if word not in _IGNORED]


def spell_out(text: str) -> str:
    """The text with players' short forms written as the game does: 'crit res' -> ..."""
    return re.sub(
        r"(?<![\w-])[A-Za-z]+(?![\w-])", lambda m: _SHORT_FORMS.get(m[0].lower(), m[0]), text
    )


@lru_cache(maxsize=60_000)
def _stem_set(text: str) -> FrozenSet[str]:
    return frozenset(stems(text))


def says(query: str, line: str) -> bool:
    """True when the line holds every word of the query, in any form and order."""
    wanted = _stem_set(query)
    return bool(wanted) and wanted <= _stem_set(line)


# Words a player adds to the name of a stat, or the game to a line that grants it.
_AMOUNT = frozenset(stems("increased additional extra more bonus"))
_MORE = frozenset(stems("more"))
_LOSS = frozenset(stems("reduced less"))
_OTHERS = frozenset(
    stems("minion minions ally allies enemy enemies companion companions totem totems offering")
    + stems("offerings shades")
)


class StatQuery:
    """A question such as "where can I get cold penetration"."""

    def __init__(self, text: str) -> None:
        self.shown = {}  # stem -> the word as asked
        for word in _WORD.findall(text.lower()):
            for part in stems(word):
                self.shown.setdefault(part, word)
        words = stems(text)
        # The game writes "+10% to Cold Resistance" for what players call "increased cold
        # resistance", so these words only decide the order.
        self.words = [word for word in words if word not in _AMOUNT] or words
        self.wanted: FrozenSet[str] = frozenset(self.words)
        self.amounts: FrozenSet[str] = frozenset(words) - self.wanted

    def without_one_word(self) -> List[Tuple[str, "StatQuery"]]:
        """(left out word, rest) for each word of a question with at least three."""
        words = list(self.shown[word] for word in dict.fromkeys(self.words))
        if len(words) < 3:
            return []
        return [
            (word, StatQuery(" ".join(words[:i] + words[i + 1 :]))) for i, word in enumerate(words)
        ]

    def is_stat(self, line: str, reworded: bool = False) -> bool:
        """True when the line gives this stat and nothing else.

        ``reworded``: also without the asked "increased". Never without "more", which
        multiplies: "increased Damage" is no answer to "more damage".
        """
        found = frozenset(stems(line))
        if found - _AMOUNT != self.wanted - _AMOUNT:
            return False
        return self.amounts <= found or (reworded and not self.amounts & _MORE)

    def rank(self, line: str) -> Optional[Tuple[int, int]]:
        """Lower is better; None when a word of the question is missing from the line.

        0 the line is this stat, 1 it holds the words side by side, 2 it holds them somewhere.
        Worse by one without the asked "increased", "more" ..., by one when it is about
        minions, enemies ..., and by three when it takes some away.
        """
        words = stems(line)
        found = frozenset(words)
        if not self.wanted or not self.wanted <= found:
            return None
        size = len(self.words)
        if found - _AMOUNT == self.wanted - _AMOUNT:
            rank = 0
        elif any(words[i : i + size] == self.words for i in range(len(words) - size + 1)):
            rank = 1
        else:
            rank = 2
        rank += bool(self.amounts - found)
        rank += bool((found & _OTHERS) - self.wanted)
        rank += 3 * bool((found & _LOSS) - self.wanted or _NEGATIVE.search(line))
        return rank, len(words)


def pattern(line: str) -> str:
    """The line with '#' for its numbers: the same for every tier of a mod."""
    return NUMBER.sub("#", line)


def merge_rolls(lines: List[str]) -> str:
    """One line for all tiers: '+(10-19) to ...' and '+(20-29) to ...' -> '+(10-29) to ...'."""
    ranges = [
        [(float(m[1] or m[3]), float(m[2] or m[3])) for m in NUMBER.finditer(line)]
        for line in lines
    ]
    spans = iter([(min(map(min, column)), max(map(max, column))) for column in zip(*ranges)])

    def write(_match: "re.Match[str]") -> str:
        low, high = next(spans)
        return f"{low:g}" if low == high else f"({low:g}-{high:g})"

    return NUMBER.sub(write, lines[0])


def pick(
    query: str,
    items: Iterable[Item],
    lines_of: Callable[[Item], Iterable[str]],
    exact: Callable[[str, str], bool] = says,
) -> Tuple[List[Item], str]:
    """(items with a line that answers the query, note for the reply).

    Items that hold all the words come first. Only when there are none, "increased",
    "more" ... are left out of the question, and the note says so.
    """
    items = list(items)
    query = spell_out(query)
    found = [i for i in items if any(exact(query, ln) or says(query, ln) for ln in lines_of(i))]
    asked = StatQuery(query)
    if found:
        also, note = same_stat(query, items, lines_of, found)
        return found + also, note
    if asked.amounts:
        found = [i for i in items if any(asked.rank(line) is not None for line in lines_of(i))]
    return found, loose_note(query) if found else ""


def same_stat(
    query: str,
    items: Iterable[Item],
    lines_of: Callable[[Item], Iterable[str]],
    found: List[Item],
) -> Tuple[List[Item], str]:
    """(items that give the stat in other words than asked, note), when ``found`` has none.

    "increased cold resistance" is found in "energy shield is increased by cold resistance",
    but the stat meant is "+10% to Cold Resistance".
    """
    asked = StatQuery(spell_out(query))
    if not asked.amounts or any(asked.is_stat(line) for item in found for line in lines_of(item)):
        return [], ""
    have = {id(item) for item in found}
    also = [
        item
        for item in items
        if id(item) not in have
        and any(asked.is_stat(line, reworded=True) for line in lines_of(item))
    ]
    if not also:
        return [], ""
    return also, f"*Includes lines that give the stat without the word {_left_out(asked)}.*\n"


def _left_out(asked: StatQuery) -> str:
    return ", ".join(f"'{word}'" for part, word in asked.shown.items() if part in asked.amounts)


def loose_note(query: str) -> str:
    """Says which words of the query a looser search left out."""
    words = _left_out(StatQuery(spell_out(query)))
    return f"*Nothing has all of these words. Searched without {words}; check each line.*\n"
