"""Tiers of rolled item mods, numbered as on the item: Tier 1 is the best.

Data flow:
    mods.json (level, prefix/suffix) + ItemModRules (what rolls where, item text)
    -> mod_ladders(): the tiers one item type can roll, best first
    -> describe_mod_tiers(): the get_mod_tiers response

A tier belongs to an item type, not to a mod: Rings stop at a lower Life roll than
Body Armours, so the same mod can be Tier 1 on a Ring and Tier 6 on a Body Armour.
Grouping and numbering are per PoB src/Classes/ItemsTab.lua, UpdateAffixControl and
its slider tooltip ("Affix: Tier N"), commit 76a451c47.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations, product
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Tuple

try:
    from .item_mod_rules import (
        DOMAIN_DESECRATED,
        GENERATION_PREFIX,
        GENERATION_SUFFIX,
        GENESIS_TREE_ONLY,
        ItemKind,
        ItemModRules,
        roll_range,
        split_numbers,
    )
    from .stat_text_match import pick, same_stat
except ImportError:
    from src.item_mod_rules import (
        DOMAIN_DESECRATED,
        GENERATION_PREFIX,
        GENERATION_SUFFIX,
        GENESIS_TREE_ONLY,
        ItemKind,
        ItemModRules,
        roll_range,
        split_numbers,
    )
    from src.stat_text_match import pick, same_stat

Mod = Dict[str, Any]
Ladder = Tuple[str, ...]  # mod ids, best first

# Classes that take rolled mods but are not worn gear
EXTRA_ITEM_TYPES = ("Life Flasks", "Mana Flasks", "Charms")
MAX_TABLES = 4
MAX_COLUMNS = 6
MAX_NAMED_BASES = 3
MAX_VARIANTS = 30
MAX_SUMS = 6


class Part(NamedTuple):
    """A mod that adds between ``low`` and ``high`` to a line of the item."""

    mod: Mod
    low: float
    high: float


class TierTable(NamedTuple):
    """Tiers that share mods, with each item type's own numbering."""

    mods: List[Mod]
    columns: List[Tuple[str, Ladder]]


def mod_base(mod_id: str) -> str:
    """'AllAttributes9_' -> 'AllAttributes'. Some ids end in underscores."""
    return mod_id.rstrip("0123456789_") or mod_id


def _is_affix(mod: Mod) -> bool:
    return mod.get("generation_type") in (GENERATION_PREFIX, GENERATION_SUFFIX)


def _ladder_key(mod: Mod) -> tuple:
    """Mods with this in common are tiers of each other: same affix type, same stats.

    Stats, not wording: "an additional Bolt" and "2 additional Bolts" are one list.
    """
    stats = tuple(s.get("stat_id") for s in mod.get("stats") or [] if s.get("stat_id"))
    return mod.get("generation_type"), mod.get("domain"), stats or mod_base(mod["mod_id"])


def _best_first(mod: Mod) -> tuple:
    """Highest level first; the bigger roll first when two tiers share a level."""
    rolls = [abs(s.get("max_value") or 0) for s in mod.get("stats") or [] if s.get("stat_id")]
    return -(mod.get("level_requirement") or 0), [-roll for roll in rolls], mod["mod_id"]


def mod_ladders(rules: ItemModRules, mods: List[Mod], item: ItemKind) -> Dict[Ladder, List[int]]:
    """Every tier list the item rolls -> which of the item's tag sets roll it.

    One list holds the prefixes (or suffixes) with the same stats, best first.
    """
    ladders: Dict[Ladder, List[int]] = defaultdict(list)
    for index, tags in enumerate(item.tag_sets):
        one_base = ItemKind(item.label, item.domain, (tags,))
        groups: Dict[tuple, List[Mod]] = defaultdict(list)
        for mod in mods:
            if rules.can_roll(mod, one_base):
                groups[_ladder_key(mod)].append(mod)
        for group in groups.values():
            group.sort(key=_best_first)
            ladders[tuple(m["mod_id"] for m in group)].append(index)
    return ladders


def _column_names(
    rules: ItemModRules,
    mods: List[Mod],
    item: ItemKind,
    ladders: Dict[Ladder, List[int]],
    wanted: set,
) -> Dict[Ladder, str]:
    """Name each ladder after the item, and name the few special bases that differ."""
    names = {}
    mods_by_id = {mod["mod_id"]: mod for mod in mods}
    chosen = [ladder for ladder in ladders if wanted & set(ladder)]
    for ladder in chosen:
        names[ladder] = item.label
        if any(other != ladder and set(other) & set(ladder) for other in chosen):
            tag_sets = {item.tag_sets[i] for i in ladders[ladder]}
            bases = {base for tags in tag_sets for base in rules.bases_by_tags.get(tags, [])}
            special = 0 < len(bases) <= MAX_NAMED_BASES
            names[ladder] += f" ({', '.join(sorted(bases)) if special else 'other bases'})"
        grown = [i for i in ladder if rules.needs_genesis_tree(mods_by_id[i], item)]
        if grown:
            tag_sets = [item.tag_sets[i] for i in ladders[ladder]]
            bases = sorted({b for tags in tag_sets for b in rules.bases_by_tags.get(tags, [])})
            if len(ladders[ladder]) < len(item.tag_sets) and "(" not in names[ladder]:
                shown = ", ".join(bases[:MAX_NAMED_BASES])
                names[ladder] += f" ({shown}{' and more' if len(bases) > MAX_NAMED_BASES else ''})"
            some = "" if len(grown) == len(ladder) else f"{', '.join(grown)}: "
            names[ladder] += f" ({some}{GENESIS_TREE_ONLY})"
    return names


def _find_mods(rules: ItemModRules, mods: List[Mod], query: str) -> List[Mod]:
    """Mods the query names by id, or else by words from their item text."""
    by_id = [m for m in mods if mod_base(m["mod_id"]).lower() == mod_base(query).lower()]
    if by_id:
        return by_id
    text = split_numbers(query)
    ranked = [(rules.text_rank(m["mod_id"], text), m) for m in mods]
    found = [(rank, m) for rank, m in ranked if rank is not None]
    if any(rank < 2 for rank, _ in found):
        found = [(rank, m) for rank, m in found if rank < 2]
    named = [m for _, m in found]

    def text_of(mod: Mod) -> List[str]:
        return rules.text.get(mod["mod_id"], [])

    if not named:
        return pick(query, mods, text_of)[0]
    return named + same_stat(query, mods, text_of, named)[0]


def asked_mods(rules: ItemModRules, mods: List[Mod], query: str) -> FrozenSet[str]:
    """The exact tiers a query points at: a full mod id, or a line copied from an item."""
    exact = {m["mod_id"] for m in mods if m["mod_id"].lower() == query.lower()}
    text = split_numbers(query)
    if not exact and text.numbers:
        exact = {m["mod_id"] for m in mods if rules.text_rank(m["mod_id"], text) == 0}
    return frozenset(exact)


def summed_mods(rules: ItemModRules, mods: List[Mod], query: str) -> List[Tuple[Part, ...]]:
    """Mods that together give a line copied from an item, fewest first.

    The item adds up mods with the same text: "90% increased Armour" can be 70% from one
    prefix and 20% from another that also gives Life.
    """
    asked = split_numbers(query)
    if len(asked.numbers) != 1:
        return []
    ladders: Dict[tuple, List[Part]] = defaultdict(list)
    for mod in mods:
        for line in rules.text.get(mod["mod_id"], []):
            roll = roll_range(line)
            if roll and split_numbers(line).words == asked.words:
                ladders[_ladder_key(mod)].append(Part(mod, *roll))
    found = []
    for size in (2, 3):
        for group in combinations(ladders.values(), size):
            for parts in product(*group):
                low, high = sum(p.low for p in parts), sum(p.high for p in parts)
                ids = [p.mod["mod_id"] for p in parts]
                if low <= asked.numbers[0] <= high and not rules.family_conflicts(ids):
                    found.append(parts)
        if found:
            break
    return sorted(found, key=lambda parts: -max(p.high for p in parts))


def tier_tables(
    rules: ItemModRules, mods: List[Mod], wanted: List[Mod], item: Optional[ItemKind]
) -> List[TierTable]:
    """The tables for these mods: on one item, or on every item type that rolls them."""
    by_id = {m["mod_id"]: m for m in mods}
    wanted_ids = {m["mod_id"] for m in wanted}
    # Only mods with the same stats can share a ladder, so the rest need not be tested
    keys = {_ladder_key(m) for m in wanted}
    related = [m for m in mods if _ladder_key(m) in keys]
    if item:
        items = [item]
    else:
        names = [*rules.item_classes(), *EXTRA_ITEM_TYPES]
        items = [kind for kind in map(rules.find_item, names) if kind]

    columns: Dict[Ladder, List[str]] = defaultdict(list)
    for kind in items:
        ladders = mod_ladders(rules, related, kind)
        for ladder, name in _column_names(rules, related, kind, ladders, wanted_ids).items():
            columns[ladder].append(name)

    tables: List[Tuple[set, List[Tuple[str, Ladder]]]] = []
    for ladder, names in columns.items():
        ids, cols = set(ladder), [(", ".join(names), ladder)]
        for table in [t for t in tables if t[0] & ids]:
            ids |= table[0]
            cols = table[1] + cols
            tables.remove(table)
        tables.append((ids, cols))
    return [
        TierTable(
            sorted((by_id[i] for i in ids), key=_best_first),
            sorted(cols, key=lambda c: -len(c[1])),
        )
        for ids, cols in tables
    ]


def _count(ladder: Ladder) -> str:
    return f"{len(ladder)} tier{'s' if len(ladder) != 1 else ''}"


def _table_title(table: TierTable) -> str:
    best = table.mods[0]
    affix = "Prefix" if best["generation_type"] == GENERATION_PREFIX else "Suffix"
    kind = f"desecrated {affix.lower()}" if best["domain"] == DOMAIN_DESECRATED else affix.lower()
    return f"## {mod_base(best['mod_id'])} ({kind})\n\n"


def _format_table(
    rules: ItemModRules, table: TierTable, asked: FrozenSet[str], certain: bool
) -> str:
    text = _table_title(table)
    columns = table.columns[:MAX_COLUMNS]
    if len(columns) == 1:
        text += f"**Rolls on:** {columns[0][0]}\n**Tiers:** {len(columns[0][1])}\n\n"
        headers = ["Tier"]
    else:
        text += "The tier depends on the item:\n"
        headers = [chr(ord("A") + i) for i in range(len(columns))]
        for header, (names, ladder) in zip(headers, columns):
            text += f"- **{header}** ({_count(ladder)}): {names}\n"
        text += "\n"
    text += f"| {' | '.join(headers)} | Item level | Roll | Name | Mod ID |\n"
    text += "|---" * (len(headers) + 4) + "|\n"
    pointer = " **<- this one**" if certain else " **<- possible**"
    for mod in table.mods:
        mod_id = mod["mod_id"]
        tiers = [
            f"T{ladder.index(mod_id) + 1}" if mod_id in ladder else "-" for _, ladder in columns
        ]
        if set(tiers) == {"-"}:
            continue
        mark = pointer if mod_id in asked else ""
        roll = rules.describe(mod_id) or "no item text in the game files"
        text += (
            f"| {' | '.join(tiers)} | {mod.get('level_requirement', 0)} | {roll} "
            f"| {mod.get('display_name') or '-'} | {mod_id}{mark} |\n"
        )
    hidden = table.columns[MAX_COLUMNS:]
    if hidden:
        text += "\nOther tiers apply on: " + "; ".join(names for names, _ in hidden)
        text += ". Pass item_type to see them.\n"
    return text + "\n"


def _format_sums(
    rules: ItemModRules, mods: List[Mod], item: ItemKind, query: str, alone: bool
) -> str:
    """Says which mods can add up to the asked line, or ""."""
    sums = summed_mods(rules, mods, query)
    if not sums:
        return ""
    tiers = {
        mod_id: f"T{number}"
        for ladder in mod_ladders(rules, mods, item)
        for number, mod_id in enumerate(ladder, 1)
    }
    text = f"**{'Or several' if alone else 'Several'} mods added together.** "
    text += "An item shows one line for mods with the same text. "
    text += "" if alone else "No single mod rolls this number. "
    text += "These fit:\n"
    for parts in sums[:MAX_SUMS]:
        text += "- " + " + ".join(
            f"{tiers[p.mod['mod_id']]} {p.mod.get('display_name') or p.mod['mod_id']} "
            f"({p.low:g}-{p.high:g})"
            for p in parts
        )
        text += "\n"
    if len(sums) > MAX_SUMS:
        text += f"- and {len(sums) - MAX_SUMS} more\n"
    return text + "Hold Alt over the item in game to see its mods one by one.\n\n"


def _format_unrolled(rules: ItemModRules, mods: List[Mod], query: str) -> str:
    """Mods that never roll on player items: implicits, essences, unique and monster mods."""
    mods = sorted(mods, key=lambda m: (-m.get("level_requirement", 0), m["mod_id"]))
    text = f"# {query}: no tiers\n\n"
    text += "These mods do not roll on player items (crafted, implicit, unique or monster mods), "
    text += "so they have no tier. Highest level first:\n\n"
    text += "| Level | Effect | Type | Mod ID |\n|---|---|---|---|\n"
    for mod in mods[:MAX_VARIANTS]:
        effect = rules.describe(mod["mod_id"]) or ", ".join(
            f"{s.get('stat_id')}: {s.get('min_value')} to {s.get('max_value')}"
            for s in mod.get("stats") or []
            if s.get("stat_id")
        )
        text += (
            f"| {mod.get('level_requirement', 0)} | {effect or '-'} "
            f"| {mod.get('generation_type_name', 'Unknown')} | {mod['mod_id']} |\n"
        )
    if len(mods) > MAX_VARIANTS:
        text += f"\n{len(mods) - MAX_VARIANTS} more not shown.\n"
    return text


def describe_mod_tiers(
    rules: ItemModRules, all_mods: List[Mod], query: str, item_type: str = ""
) -> str:
    """The get_mod_tiers answer for a mod id, its base name, or words from its item text."""
    item = rules.find_item(item_type) if item_type else None
    if item_type and not item:
        return (
            f"Error: unknown item_type '{item_type}'. Use a base item name or one of: "
            f"{', '.join([*rules.item_classes(), *EXTRA_ITEM_TYPES])}"
        )
    rollable = [m for m in all_mods if _is_affix(m) and rules.is_random_roll(m["mod_id"])]
    on_item = [m for m in rollable if rules.can_roll(m, item)] if item else rollable
    tables = tier_tables(rules, on_item, _find_mods(rules, on_item, query), item)

    if not tables:
        if item and tier_tables(rules, rollable, _find_mods(rules, rollable, query), None):
            return (
                f"# {query}: cannot roll on {item.label}\n\n"
                "Leave out item_type to see which items roll it.\n"
            )
        others = _find_mods(rules, all_mods, query)
        if others:
            return _format_unrolled(rules, others, query)
        return (
            f"# No Mod Tiers Found\n\nNo mod matches '{query}'. Use words from the item text "
            "('maximum life') or a mod id ('IncreasedLife'); `search_mods_by_stat` finds more.\n"
        )

    # The closest wording first: 'maximum life' before 'maximum life on kill'
    tables.sort(key=lambda t: len(" ".join(rules.text.get(t.mods[0]["mod_id"], [])).split()))
    text = f"# Mod Tiers: {query}" + (f" on {item.label}" if item else "") + "\n\n"
    text += "Tier 1 is the best roll. Item level is the lowest one that can roll the tier.\n\n"
    asked = asked_mods(rules, on_item, query)
    sums = _format_sums(rules, on_item, item, query, bool(asked)) if item else ""
    # Neighbouring tiers overlap and mods add up, so one number can have several origins
    certain = len(asked) == 1 and not sums
    text += sums
    text += "".join(_format_table(rules, table, asked, certain) for table in tables[:MAX_TABLES])
    if tables[MAX_TABLES:]:
        names = dict.fromkeys(mod_base(t.mods[0]["mod_id"]) for t in tables[MAX_TABLES:])
        text += f"**Also matching ({len(names)}):** {', '.join(list(names)[:MAX_VARIANTS])}\n\n"
    return text
