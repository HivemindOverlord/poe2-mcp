"""Where a player can get a stat: items, uniques, passives and gems, by the text the game shows.

Data flow:
    mods/mod_rules.json + spawn_tags.json     rolled mods and the item types they roll on
    base_items/base_item_details.json         implicits of base items
    uniques/uniques.json                      mod lines of uniques
    support_gems.json, skill_gems_v2.json     gem stats, put into words by stat_descriptions
    StatSourceIndex                           passive tree and ascendancy nodes
    -> StatSources.find() -> format_sources() -> find_stat_sources

A question with "_" in it is a stat id ("base_maximum_life") and is looked up by id.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple

try:
    from .base_item_view import implicit_lines
    from .calculator.v2_spell_db import skill_by_id
    from .data.stat_source_index import StatSourceIndex, get_stat_source_index
    from .gem_wording import support_lines, switches
    from .item_mod_rules import (
        DOMAIN_NAMES,
        GENESIS_TREE_ONLY,
        ItemModRules,
        get_item_mod_rules,
        load_mods,
    )
    from .stat_text_match import NUMBER, StatQuery, merge_rolls, pattern
except ImportError:  # direct execution
    from src.base_item_view import implicit_lines
    from src.calculator.v2_spell_db import skill_by_id
    from src.data.stat_source_index import StatSourceIndex, get_stat_source_index
    from src.gem_wording import support_lines, switches
    from src.item_mod_rules import (
        DOMAIN_NAMES,
        GENESIS_TREE_ONLY,
        ItemModRules,
        get_item_mod_rules,
        load_mods,
    )
    from src.stat_text_match import NUMBER, StatQuery, merge_rolls, pattern

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Only what a player can roll or craft: monster and map mods have other types or domains.
GEAR_ROLLS = {1: "prefix", 2: "suffix", 5: "corruption"}

# item_classes() leaves these out: their mods are a domain of their own.
_FLASKS_AND_CHARMS = ("Life Flask", "Mana Flask", "Charm")

# Gems have their own wording; stat_descriptions.json covers the rest.
_GEM_TEXT_FILES = (
    "gem_stat_descriptions.json",
    "skill_stat_descriptions.json",
    "stat_descriptions.json",
)
_SPIRIT_CHANGE = re.compile(r".*% (?:increased|reduced) Spirit")
_ON_ITEM = re.compile(r"(.+?) (?:on|for|from) (?:an? |the )?(.+)", re.I)  # "life on a ring"
_SLOT = re.compile(r"\{(\d+)(:\+d)?\}")  # {0} or {0:+d}
_LINK = re.compile(r"\[(?:[^\]|]*\|)?([^\]]*)\]")  # [Shown] or [InternalName|Shown]

SECTIONS = (
    ("items", "Item mods"),
    ("bases", "Base item implicits"),
    ("uniques", "Uniques"),
    ("passive_nodes", "Passive tree nodes"),
    ("ascendancy_nodes", "Ascendancy nodes"),
    ("supports", "Support gems"),
    ("skills", "Skills"),
)

Rank = Tuple[int, int]
Hit = Tuple[Rank, List[str]]  # how good, and the lines in the order to show


@dataclass
class Source:
    """One thing that has the stat."""

    label: str
    lines: List[str]
    stat_ids: FrozenSet[str] = frozenset()
    order: int = 0  # among equally good answers, lower comes first
    is_gem: bool = False  # some gem stats have no text, only an id
    items: FrozenSet[str] = frozenset()  # the item types a rolled mod is on


@dataclass
class Found:
    """Sources per section, best first, before any limit."""

    sections: Dict[str, List[Source]] = field(default_factory=dict)
    left_out: str = ""  # the word dropped from the question to find anything
    item_type: str = ""  # "... on ring": only this item type's mods are listed

    @property
    def total(self) -> int:
        return sum(len(sources) for sources in self.sections.values())


def _read(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        logger.warning(f"stat_sources: cannot read {path.name}: {e}")
        return {}


def _and_more(names: List[str], shown: int = 10) -> str:
    more = f" (+{len(names) - shown} more)" if len(names) > shown else ""
    return ", ".join(names[:shown]) + more


class StatSources:
    """Everything in one data directory that grants a stat; read on the first question."""

    def __init__(self, data_dir: Path = DATA_DIR, index: Optional[StatSourceIndex] = None) -> None:
        self.game = data_dir / "game"
        self.data_dir = data_dir
        self.index = index or StatSourceIndex(data_dir)
        self._lock = threading.Lock()
        self._sources: Dict[str, List[Source]] = {}
        self._item_texts: Dict[str, Dict[str, Any]] = {}  # stat id -> stat_descriptions record

    def _load(self) -> Dict[str, List[Source]]:
        with self._lock:  # questions run in worker threads
            if not self._sources:
                self.index._ensure_built()
                mods = {m["mod_id"]: m for m in self._mods()}
                texts = self._stat_texts(_GEM_TEXT_FILES)
                self._item_texts = self._stat_texts(_GEM_TEXT_FILES[::-1])
                supports = _read(self.game / "support_gems" / "support_gems.json")
                gems = list((supports.get("support_gems") or {}).values())
                self._sources = {
                    "items": self._items(mods),
                    "bases": self._bases(mods),
                    "uniques": self._uniques(mods),
                    "passive_nodes": self._passives(),
                    "ascendancy_nodes": self._ascendancies(),
                    "supports": self._supports(gems),
                    "skills": self._skills(gems, texts),
                }
        return self._sources

    # ---- reading ---------------------------------------------------------

    def _mods(self) -> List[Dict[str, Any]]:
        path = self.game / "mods" / "mods.json"
        try:
            mods = load_mods(path).get("mods") or []
        except (OSError, ValueError) as e:
            logger.warning(f"stat_sources: cannot read {path.name}: {e}")
            return []
        return list(mods.values()) if isinstance(mods, dict) else mods

    def _items(self, mods: Dict[str, Dict[str, Any]]) -> List[Source]:
        """Rolled mods, one entry for all tiers, with the item types they roll on."""
        rules = get_item_mod_rules(self.data_dir)
        names = [*rules.item_classes(), *_FLASKS_AND_CHARMS]
        kinds = [(name, rules.find_item(name)) for name in names]
        known: Dict[tuple, FrozenSet[str]] = {}
        grown: Dict[tuple, FrozenSet[str]] = {}
        groups: Dict[tuple, List[Tuple[Dict[str, Any], FrozenSet[str]]]] = {}
        for mod in mods.values():
            roll = GEAR_ROLLS.get(mod.get("generation_type"))
            lines = rules.text.get(mod["mod_id"])
            if not roll or not lines or mod.get("domain") not in DOMAIN_NAMES:
                continue
            weights = rules.spawn_weights.get(mod["mod_id"], [])
            key = (mod["domain"], tuple(map(tuple, weights)))
            if key not in known:
                known[key] = frozenset(n for n, kind in kinds if kind and rules.can_roll(mod, kind))
                grown[key] = frozenset(
                    n for n, kind in kinds if kind and rules.needs_genesis_tree(mod, kind)
                )
            for classes, tree in ((known[key] - grown[key], False), (grown[key], True)):
                if classes:
                    group = (tuple(map(pattern, lines)), roll, mod["domain"], tree)
                    groups.setdefault(group, []).append((mod, classes))
        sources = []
        for (_, roll, domain, tree), members in groups.items():
            source = self._item_source(rules, roll, domain, members)
            if tree:
                source.label += f" ({GENESIS_TREE_ONLY})"
                source.order = 1
            sources.append(source)
        return sources

    @staticmethod
    def _item_source(
        rules: ItemModRules,
        roll: str,
        domain: int,
        members: List[Tuple[Dict[str, Any], FrozenSet[str]]],
    ) -> Source:
        texts = [rules.text[mod["mod_id"]] for mod, _ in members]

        def height(index: int) -> float:
            numbers = [float(m[2] or m[3]) for m in NUMBER.finditer(" ".join(texts[index]))]
            return abs(sum(numbers))

        everywhere = frozenset().union(*(classes for _, classes in members))
        top = max(height(i) for i in range(len(members)))
        best = frozenset().union(
            *(classes for i, (_, classes) in enumerate(members) if height(i) == top)
        )
        kind = f"desecrated {roll}" if DOMAIN_NAMES[domain] == "desecrated" else roll
        label = f"{kind} on {', '.join(sorted(everywhere))}"
        if best != everywhere:
            label += f"; highest rolls only on {', '.join(sorted(best))}"
        return Source(
            label,
            [merge_rolls(list(tiers)) for tiers in zip(*texts)],
            frozenset().union(*(_stat_ids(mod) for mod, _ in members)),
            order=1 if kind != roll or roll == "corruption" else 0,
            items=everywhere,
        )

    def _bases(self, mods: Dict[str, Dict[str, Any]]) -> List[Source]:
        details = _read(self.game / "base_items" / "base_item_details.json").get("items") or {}
        groups: Dict[tuple, List[str]] = {}
        ids: Dict[tuple, FrozenSet[str]] = {}
        for base in _read(self.game / "base_items" / "base_items.json").get("base_items") or []:
            detail = details.get(base.get("id")) or {}
            lines = tuple([*_base_spirit(detail), *implicit_lines(detail)])
            name = base.get("name") or ""
            if not lines or not name or "DNT" in name:
                continue
            groups.setdefault(lines, []).append(name)
            found = [_stat_ids(mods.get(i) or {}) for i in base.get("implicit_mods") or []]
            ids[lines] = ids.get(lines, frozenset()).union(*found)
        return [
            Source(_and_more(sorted(set(names))), list(lines), ids[lines])
            for lines, names in groups.items()
        ]

    def _uniques(self, mods: Dict[str, Dict[str, Any]]) -> List[Source]:
        details = _read(self.game / "base_items" / "base_item_details.json").get("items") or {}
        bases = _read(self.game / "base_items" / "base_items.json").get("base_items") or []
        spirit = {
            base.get("name"): _base_spirit(details.get(base.get("id")) or {}) for base in bases
        }
        sources = []
        for unique in _read(self.game / "uniques" / "uniques.json").get("uniques") or []:
            lines = unique.get("mods") or []
            if lines and unique.get("name"):
                ids = [_stat_ids(mods.get(i) or {}) for i in unique.get("mod_ids") or []]
                label = " ".join(filter(None, [unique["name"], f"({unique.get('base') or '?'})"]))
                lines = _with_base_spirit(lines, spirit.get(unique.get("base")) or [])
                sources.append(Source(label, lines, frozenset().union(*ids)))
        return sources

    def _passives(self) -> List[Source]:
        order = {"keystone": 0, "notable": 0, "small": 1}
        # Ascendancy nodes have their own section, which names the ascendancy.
        skip = bool(self.index._ascendancy_nodes)
        nodes = [
            (f"{n['name']} ({n['kind']})", n["stats"], order.get(n["kind"], 1))
            for n in self.index._passive_nodes
            if not (skip and n["is_ascendancy"]) and "DNT" not in n["name"]
        ]
        return _counted(nodes)

    def _ascendancies(self) -> List[Source]:
        return _counted(
            (
                f"{n['name']} ({n['ascendancy']}/{n['base_class']})",
                n["stats"],
                0 if "notable" in n["kind"] else 1,
            )
            for n in self.index._ascendancy_nodes
        )

    def _stat_texts(self, files: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """Stat id -> its description, from the first file that has one."""
        texts: Dict[str, Dict[str, Any]] = {}
        for name in files:
            for record in _read(self.game / "stat_descriptions" / name).get("descriptions") or []:
                for stat_id in record.get("stat_ids") or []:
                    texts.setdefault(stat_id, record)
        return texts

    @staticmethod
    def _supports(gems: List[Dict[str, Any]]) -> List[Source]:
        return [
            Source(
                gem.get("gem_name") or gem.get("name") or "?",
                support_lines({stat_id: value})[0] or [f"{stat_id}: {value}"],
                frozenset({stat_id}),
                is_gem=True,
            )
            for gem in gems
            for stat_id, value in (gem.get("effects") or {}).items()
        ] + [
            Source(
                gem.get("gem_name") or gem.get("name") or "?",
                lines,
                frozenset({stat_id}),
                is_gem=True,
            )
            for gem in gems
            for stat_id in switches((skill_by_id(gem.get("id") or "").get("statSets") or [{}])[0])
            if stat_id not in (gem.get("effects") or {})
            and (lines := support_lines({stat_id: 1})[0])
            and "DNT" not in lines[0]
        ]

    def _skills(self, gems: List[Dict[str, Any]], texts: Dict[str, Any]) -> List[Source]:
        """One entry per stat; supports have their own section."""
        supports = {gem.get("gem_name") for gem in gems} | {gem.get("name") for gem in gems}
        sources = []
        for stat_id, names in self.index._skill_index.items():
            names = [name for name in names if name not in supports]
            if names:
                text = _plain((texts.get(stat_id) or {}).get("primary_template"))
                sources.append(
                    Source(_and_more(names), [text or stat_id], frozenset({stat_id}), is_gem=True)
                )
        return sources

    # ---- asking ----------------------------------------------------------

    def find(self, question: str) -> Found:
        """Every source of the stat, best answers first."""
        sources = self._load()
        if "_" in question:
            wanted = question.lower().strip()
            return self._pick(sources, lambda source: self._rank_ids(source, wanted))
        on_item = _ON_ITEM.fullmatch(question.strip())
        kind = get_item_mod_rules(self.data_dir).find_item(on_item[2]) if on_item else None
        if kind:
            rolled = [s for s in sources.get("items", []) if kind.label in s.items]
            found = self._pick(
                {"items": rolled},
                lambda source, q=StatQuery(on_item[1]): self._rank_text(source, q),
            )
            if found.total:
                found.item_type = kind.label
                return found
        query = StatQuery(question)
        found = self._pick(sources, lambda source: self._rank_text(source, query))
        if found.total:
            return found
        for word, rest in query.without_one_word():
            closest = self._pick(sources, lambda source, q=rest: self._rank_text(source, q))
            if closest.total > found.total:
                found = closest
                found.left_out = word
        return found

    @staticmethod
    def _pick(sources: Dict[str, List[Source]], rank: Callable[[Source], Optional[Hit]]) -> Found:
        found = Found()
        for section, candidates in sources.items():
            hits = [(rank(source), source) for source in candidates]
            ranked = [
                ((hit[0][0], source.order, hit[0][1]), replace(source, lines=hit[1]))
                for hit, source in hits
                if hit is not None
            ]
            ranked.sort(key=lambda pair: pair[0])
            found.sections[section] = [source for _, source in ranked]
        return found

    def _rank_ids(self, source: Source, wanted: str) -> Optional[Hit]:
        ids = [(int(i != wanted), len(i), i) for i in source.stat_ids if wanted in i.lower()]
        if not ids:
            return None
        other, length, stat_id = min(ids)
        # Which of its lines is that stat? The one with the words of the stat's description.
        for variant in (self._item_texts.get(stat_id) or {}).get("variants") or []:
            by_text = self._rank_text(source, StatQuery(_plain(variant.get("template"))))
            if by_text:
                return (other, length), by_text[1]
        if len(source.lines) > 1:
            return (other, length), ["one of: " + "; ".join(source.lines)]
        return (other, length), source.lines

    @staticmethod
    def _rank_text(source: Source, query: StatQuery) -> Optional[Hit]:
        """The best line's rank, and the lines with the matching ones first."""
        ranks = [query.rank(line) for line in source.lines]
        matching = sorted((r, i) for i, r in enumerate(ranks) if r is not None)
        if matching:
            first = [i for _, i in matching]
            rest = [i for i, r in enumerate(ranks) if r is None]
            return matching[0][0], [source.lines[i] for i in first + rest]
        if source.is_gem:
            by_id = query.rank(" ".join(source.stat_ids).replace("_", " "))
            if by_id:
                return (by_id[0] + 3, by_id[1]), source.lines
        return None


def _base_spirit(details: Dict[str, Any]) -> List[str]:
    """The Spirit a sceptre has of its own: a property of the item, not a mod."""
    return [f"{details['spirit']} Spirit"] if details.get("spirit") else []


def _with_base_spirit(lines: List[str], base: List[str]) -> List[str]:
    """A unique sceptre's lines plus its base's Spirit, which some raise, halve or remove."""
    if not base or "Has No Spirit" in lines:
        return lines
    changes = [line for line in lines if _SPIRIT_CHANGE.fullmatch(line)]
    if not changes:
        return [*lines, f"{base[0]} (from its base)"]
    return [f"{line} (its base has {base[0]})" if line in changes else line for line in lines]


def _stat_ids(mod: Dict[str, Any]) -> FrozenSet[str]:
    return frozenset(s["stat_id"] for s in mod.get("stats") or [] if s.get("stat_id"))


def _counted(nodes: Iterable[Tuple[str, List[str], int]]) -> List[Source]:
    """Equal nodes become one source with a count."""
    counts = Counter((label, tuple(stats), order) for label, stats, order in nodes)
    return [
        Source(label + (f" ×{count}" if count > 1 else ""), list(stats), order=order)
        for (label, stats, order), count in counts.items()
    ]


def _plain(template: Optional[str]) -> str:
    """'{0:+d} to maximum [Life]' -> '+# to maximum Life'."""
    text = _SLOT.sub(lambda slot: "+#" if slot[2] else "#", template or "")
    return _LINK.sub(r"\1", text)


_SHARED: Dict[Path, StatSources] = {}


def get_stat_sources() -> StatSources:
    """One shared instance per process."""
    return _SHARED.setdefault(DATA_DIR, StatSources(DATA_DIR, get_stat_source_index()))


def format_sources(question: str, found: Found, limit: int) -> str:
    """The reply of find_stat_sources."""
    lines = [f"# Stat sources for `{question}`", ""]
    if not found.total:
        lines += [
            "No item mods, uniques, passive nodes or gems match that. Try fewer words "
            "(`cold penetration` instead of a whole sentence), or `explain_mechanic` with "
            "`cluster: true` for the wide net.",
            "",
        ]
    if found.item_type:
        lines += [
            f"*Only mods that roll on {found.item_type}. The numbers span every item type listed: "
            f'`get_mod_tiers` with `item_type: "{found.item_type}"` has the exact rolls and item '
            "levels. Leave the item out of the query to see uniques, passives and gems too.*",
            "",
        ]
    if found.left_out:
        lines += [f"**Nothing has all those words.** Closest, without `{found.left_out}`:", ""]
    cut = False
    for section, title in SECTIONS:
        sources = found.sections.get(section) or []
        if not sources:
            continue
        shown = sources[:limit]
        cut = cut or len(shown) < len(sources)
        count = f"{len(shown)} of {len(sources)}" if len(shown) < len(sources) else len(sources)
        lines.append(f"## {title} ({count})")
        for source in shown:
            # A unique has many lines; only the first is what was asked for.
            most = 1 if section == "uniques" else 3
            left = len(source.lines) - most
            text = "; ".join(source.lines[:most])
            text += f" (+{left} more line{'s' if left > 1 else ''})" if left > 0 else ""
            if section == "items":
                lines.append(f"- {text} — {source.label}")
            elif section == "skills":
                lines.append(f"- {text} (`{next(iter(source.stat_ids))}`): {source.label}")
            else:
                lines.append(f"- **{source.label}**: {text}")
        lines.append("")
    if cut:
        lines += [
            "*Not everything is shown, best matches first. Use a more specific query, or a "
            "higher `limit` (at most 500).*",
            "",
        ]
    lines += [
        "*Item rolls span all tiers (`get_mod_tiers` lists them). Not covered: runes and other "
        "augments, essence-only mods, and uniques whose mods are not known yet.*",
        "",
        "---",
        "**Sources**: data/game mods, base_items, uniques, support_gems, skill_gems_v2, "
        "ascendancies; psg_passive_nodes.",
    ]
    return "\n".join(lines)
