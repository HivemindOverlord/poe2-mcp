"""Which mods an item can have, by the game's own rules.

Data flow:
    data/game/mods/mod_rules.json    families, tags a mod adds, item type tags, text
    data/game/mods/spawn_tags.json   ordered (tag, weight) pairs per mod
    data/game/base_items/base_items.json   base -> type, own tags, implicits, domain
    -> ItemModRules -> get_available_mods / validate_item_mods / search_mods_by_stat

The spawn rule: walk a mod's (tag, weight) pairs in order; the first tag the item
has decides. Weight 0 means it cannot roll. "Fire Resistance" lists `armour`, not
`boots`, so matching on the slot name alone misses it.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

try:
    from .data.shared_json import load_shared_json
    from .stat_text_match import says, spell_out
except ImportError:  # direct execution
    from src.data.shared_json import load_shared_json
    from src.stat_text_match import says, spell_out

logger = logging.getLogger(__name__)

MOD_RULES_SOURCE = "mods.datc64 (Family, SpawnTags, SpawnWeight) + item type tags (.it)"

DOMAIN_NAMES = {1: "item", 2: "flask and charm", 11: "jewel", 28: "desecrated"}

GENERATION_PREFIX, GENERATION_SUFFIX, GENERATION_CORRUPTED = 1, 2, 5
DOMAIN_ITEM = 1
DOMAIN_JEWEL = 11
DOMAIN_DESECRATED = 28  # rolls on ordinary items and jewels, by the same tags

# Granted at runtime, so absent from the game's item files (per PoB
# src/Export/Scripts/bases.lua, commit 76a451c47).
_RUNTIME_TAGS = frozenset({"genesis_tree_minion", "genesis_tree_caster"})

# What the tools call that. The Genesis Tree grows items from Breach Wombgifts
# (keywordpopups.datc64 "Wombgifts"); ordinary drops never have its mods.
GENESIS_TREE_ONLY = "only on items grown on the Genesis Tree, never on ordinary drops"

_NUMBER = re.compile(r"\((-?[\d.]+)-(-?[\d.]+)\)|(-?\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class ItemKind:
    """A base item, or every distinct tag set within a class such as Boots."""

    label: str
    domain: int
    tag_sets: Tuple[FrozenSet[str], ...]


@dataclass
class TextQuery:
    """A stat line split into its words and the numbers in it."""

    words: str
    numbers: List[float] = field(default_factory=list)


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"item_mod_rules: cannot read {path.name}: {e}")
        return {}


def load_mods(path: Path) -> Dict[str, Any]:
    """The parsed mods file, re-read only when it changes on disk (it is 20+ MB).

    Callers share one object and must not modify it.
    """
    return load_shared_json(path)


def _name_key(name: str) -> str:
    return " ".join((name or "").lower().replace("_", " ").replace("-", " ").split())


def split_numbers(line: str) -> TextQuery:
    """'+38% to Cold Resistance' -> words '% to cold resistance', numbers [38]."""
    numbers = [float(m[3]) for m in _NUMBER.finditer(line) if m[3]]
    words = _NUMBER.sub(" ", line.replace("#", " ")).replace("+", " ").lower()
    return TextQuery(" ".join(words.replace(" %", " ").replace("%", " ").split()), numbers)


def roll_range(line: str) -> Optional[Tuple[float, float]]:
    """'(27-32)% increased Armour' -> (27, 32); None unless the line has one number."""
    found = list(_NUMBER.finditer(line))
    if len(found) != 1:
        return None
    low, high = (found[0][1], found[0][2]) if found[0][1] else (found[0][3], found[0][3])
    return float(low), float(high)


class ItemModRules:
    """Answers "can this mod be on that item?" for one data directory."""

    def __init__(self, data_dir: Path) -> None:
        game = data_dir / "game"
        rules = _read_json(game / "mods" / "mod_rules.json")
        self.families: Dict[str, List[str]] = rules.get("families", {})
        self.adds_tags: Dict[str, List[str]] = rules.get("adds_tags", {})
        self.text: Dict[str, List[str]] = rules.get("text", {})
        self._type_tags: Dict[str, List[str]] = rules.get("item_type_tags", {})
        spawn = _read_json(game / "mods" / "spawn_tags.json")
        self.spawn_weights: Dict[str, List[list]] = spawn.get("spawn_weights", {})
        self._kinds: Dict[str, ItemKind] = {}
        self._categories: List[str] = []
        self.bases_by_tags: Dict[FrozenSet[str], List[str]] = {}
        if self._type_tags and self.spawn_weights:
            self._index_items(_read_json(game / "base_items" / "base_items.json"))

    @property
    def available(self) -> bool:
        """False on a data directory without the rule files (older data release)."""
        return bool(self._kinds)

    # ---- items ---------------------------------------------------------

    def _base_tags(self, base: Dict[str, Any]) -> FrozenSet[str]:
        tags = set(self._type_tags.get((base.get("base_type") or "").lower(), []))
        tags.update(base.get("tags") or [])
        for implicit in base.get("implicit_mods") or []:
            tags.update(self.adds_tags.get(implicit, []))
        if tags & {"belt", "ring"}:
            tags |= _RUNTIME_TAGS
        return frozenset(tags)

    def _index_items(self, base_items: Dict[str, Any]) -> None:
        """Index bases by name, class and tag. Names win over classes, classes over tags."""
        groups: Tuple[Dict, Dict, Dict] = ({}, {}, {})
        used_tags = {entry[0] for pairs in self.spawn_weights.values() for entry in pairs}
        for base in base_items.get("base_items") or []:
            tags = self._base_tags(base)
            name = base.get("name") or ""
            if not tags or not name or "DNT" in name:
                continue
            self.bases_by_tags.setdefault(tags, []).append(name)
            domain = base.get("mod_domain") or DOMAIN_ITEM
            classes = {
                base.get(k) for k in ("item_class", "item_class_name", "item_class_category")
            }
            shared_tags = tags & used_tags
            if base.get("unmodifiable"):
                # An ascendancy's own gloves have mods of their own: known by name only
                classes, shared_tags = set(), frozenset()
            for group, labels in zip(groups, ({name}, classes - {None, ""}, shared_tags)):
                for label in labels:
                    entry = group.setdefault((_name_key(label)), (label, {}))
                    entry[1].setdefault((domain, tags))
        for group in reversed(groups):
            for key, (label, variants) in group.items():
                # One name can span domains (a class holding a quest item): keep the common one
                domains = [domain for domain, _ in variants]
                domain = max(set(domains), key=lambda d: (domains.count(d), -d))
                sets = tuple(tags for d, tags in variants if d == domain)
                self._kinds[key] = ItemKind(label, domain, sets)
        categories = {b.get("item_class_category") for b in base_items.get("base_items") or []}
        self._categories = sorted(
            c for c in categories if c and _name_key(c) in self._kinds and self._is_gear(c)
        )

    def _is_gear(self, category: str) -> bool:
        """Can bases of this class take rolled mods a player would wear?"""
        kind = self._kinds[_name_key(category)]
        rollable = {e[0] for pairs in self.spawn_weights.values() for e in pairs if e[1]}
        return kind.domain in (DOMAIN_ITEM, DOMAIN_JEWEL) and any(
            (tags & rollable) - {"default"} for tags in kind.tag_sets
        )

    def find_item(self, name: str) -> Optional[ItemKind]:
        """A base ("Vile Robe"), a class ("Boots", "Two Hand Sword") or a tag ("int_armour")."""
        key = _name_key(name)
        for candidate in (key, f"{key}s", key[:-1] if key.endswith("s") else key):
            if candidate in self._kinds:
                return self._kinds[candidate]
        return None

    def item_classes(self) -> List[str]:
        """Gear classes find_item() accepts, for help text."""
        return self._categories

    # ---- mods ----------------------------------------------------------

    def mod_families(self, mod_id: str) -> List[str]:
        """The game's families; the id without its tier number when they are unknown."""
        return self.families.get(mod_id) or [mod_id.rstrip("0123456789_") or mod_id]

    def is_random_roll(self, mod_id: str) -> bool:
        """False for mods that only crafting adds (essences, alloys): weight 0 everywhere."""
        return any(weight for _, weight in self.spawn_weights.get(mod_id, []))

    def _tags_allow(self, mod_id: str, tags: Iterable[str]) -> bool:
        for tag, weight in self.spawn_weights.get(mod_id, []):
            if tag in tags:
                return bool(weight)
        return False

    def can_roll(self, mod: Dict[str, Any], item: ItemKind, extra_tags: Iterable[str] = ()) -> bool:
        """Can this mod roll on the item (for a class: on any of its bases)?"""
        domain = mod.get("domain")
        if domain != item.domain and not (
            domain == DOMAIN_DESECRATED and item.domain in (DOMAIN_ITEM, DOMAIN_JEWEL)
        ):
            return False
        extra = frozenset(extra_tags)
        return any(self._tags_allow(mod["mod_id"], tags | extra) for tags in item.tag_sets)

    def needs_genesis_tree(self, mod: Dict[str, Any], item: ItemKind) -> bool:
        """True when the item can have the mod, but only if it was grown on the Genesis Tree."""
        return self.can_roll(mod, item) and not any(
            self._tags_allow(mod["mod_id"], tags - _RUNTIME_TAGS) for tags in item.tag_sets
        )

    def family_conflicts(self, mod_ids: Iterable[str]) -> List[Tuple[str, str, str]]:
        """(first mod, second mod, family) for every pair that excludes each other."""
        owner: Dict[str, str] = {}
        conflicts = []
        for mod_id in mod_ids:
            for family in self.mod_families(mod_id):
                if family in owner:
                    conflicts.append((owner[family], mod_id, family))
                else:
                    owner[family] = mod_id
        return conflicts

    def item_errors(self, mods: List[Dict[str, Any]], item: ItemKind) -> List[str]:
        """Why these mods cannot be on the item; [] when they can."""
        rolled = [
            m
            for m in mods
            if m.get("generation_type")
            in (GENERATION_PREFIX, GENERATION_SUFFIX, GENERATION_CORRUPTED)
            and self.is_random_roll(m["mod_id"])
        ]
        errors = [
            f"{m['mod_id']} cannot roll on {item.label}"
            for m in rolled
            if not self.can_roll(m, item)
        ]
        if errors:
            return errors

        # Some mods add tags that shut others out (a fire-only spell weapon).
        # Order matters, so it is only impossible when each blocks the other.
        def blocks(first: Dict[str, Any], second: Dict[str, Any]) -> bool:
            added = self.adds_tags.get(first["mod_id"])
            return bool(added) and not self.can_roll(second, item, added)

        for index, first in enumerate(rolled):
            for second in rolled[index + 1 :]:
                if blocks(first, second) and blocks(second, first):
                    errors.append(f"{first['mod_id']} and {second['mod_id']} exclude each other")
        return errors

    # ---- text ----------------------------------------------------------

    def describe(self, mod_id: str) -> str:
        """The mod as an item shows it, e.g. '+(36-40)% to Fire Resistance'."""
        return " / ".join(self.text.get(mod_id, []))

    def text_rank(self, mod_id: str, query: TextQuery) -> Optional[int]:
        """How well a mod's text answers a query; lower is better, None is no match.

        0 same words and the numbers fit the roll, 1 same words (or the mod's id:
        "increased life" is IncreasedLife), 2 contains every word.
        """
        lines = self.text.get(mod_id)
        if not lines or not query.words:
            return None
        query = TextQuery(spell_out(query.words), query.numbers)
        for line in lines:
            if split_numbers(line).words == query.words:
                return 0 if self._numbers_fit(line, query.numbers) else 1
        if mod_id.rstrip("0123456789_").lower() == query.words.replace(" ", ""):
            return 1
        words = set(split_numbers(" ".join(lines)).words.split())
        if all(word in words for word in query.words.split()):
            return 2
        return 2 if says(query.words, " ".join(lines)) else None

    @staticmethod
    def _numbers_fit(line: str, numbers: List[float]) -> bool:
        ranges = [
            sorted((float(m[1]), float(m[2]))) if m[1] else [float(m[3])] * 2
            for m in _NUMBER.finditer(line)
        ]
        return len(ranges) == len(numbers) and all(
            low <= number <= high for number, (low, high) in zip(numbers, ranges)
        )


@lru_cache(maxsize=4)
def get_item_mod_rules(data_dir: Path) -> ItemModRules:
    """One shared instance per data directory."""
    return ItemModRules(data_dir)
