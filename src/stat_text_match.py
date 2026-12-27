"""How well a line of game text answers a player's question about a stat.

"cold penetration" has to find "Damage Penetrates 6% Cold Resistance", and "maximum life"
should list "+(10-19) to maximum Life" before "Enemies explode for a tenth of their maximum Life".
"""

from __future__ import annotations

import re
from typing import FrozenSet, List, Optional, Tuple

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


# Words a player adds to the name of a stat, or the game to a line that grants it.
_AMOUNT = frozenset(stems("increased additional extra more bonus"))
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
