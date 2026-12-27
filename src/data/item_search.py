"""
Item search over canonical game data (backs the ``search_items`` MCP tool).

Data flow:
    data/game/base_items/base_items.json  --\
                                             >-- FreshDataProvider --> search_items()
    data/game/uniques/uniques.json        --/                          --> ranked records

Replaces the pre-0.5 ``data/poe2_datc64.db`` SQLite mirror (never regenerated,
no builder script in the repo) so ``search_items`` serves the same 1.0 data
as ``list_all_base_items`` / ``inspect_base_item`` / ``inspect_unique`` with no
DB build step.

Pure functions: ``search_items`` takes the base-item dict and unique list as
arguments so it can be unit-tested without touching the provider singleton.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

try:
    from ..stat_text_match import StatQuery, loose_note, says
except ImportError:  # direct execution
    from src.stat_text_match import StatQuery, loose_note, says

MAX_QUERY_LENGTH = 100
DEFAULT_LIMIT: Optional[int] = None  # None = return every match

# Item classes a character can equip or socket.
EQUIPMENT_CLASSES = frozenset(
    (
        "Amulet|Belt|Body Armour|Boots|Bow|Buckler|Claw|CrestShield|Crossbow|Dagger|Flail|Focus|"
        "Gloves|Helmet|Jewel|LifeFlask|ManaFlask|One Hand Axe|One Hand Mace|One Hand Sword|"
        "Quiver|Ring|Sceptre|Spear|Staff|Talisman|Targe|TowerShield|TrapTool|Two Hand Axe|"
        "Two Hand Mace|Two Hand Sword|UtilityFlask|Wand|Warstaff"
    ).split("|")
)

# Rarity filter values -> which record kinds they select.
_RARITY_KINDS = {
    "unique": {"unique"},
    "normal": {"base"},
    "base": {"base"},
    "magic": {"base"},
    "rare": {"base"},
}

_VARIANT_TAG = re.compile(r"^\{variant:([\d,]+)\}")
_ANY_TAG = re.compile(r"\{[a-z]+:[^}]*\}")


def _norm(text: str) -> str:
    """Lowercase, drop accents and punctuation, collapse whitespace (Arvil's -> arvils)."""
    text = unicodedata.normalize("NFKD", text or "")
    text = re.sub(r"[^a-z0-9\s]", "", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _class_matches(wanted: str, *candidates: str) -> bool:
    """Item-class filter: exact, plural-tolerant, punctuation/space-insensitive.

    "targe" matches item_class "Targe" and item_class_name "Targes";
    "tower shield" matches "TowerShield"; "Shield" deliberately does NOT
    match "TowerShield" (1.0 split shields into three distinct classes).
    """
    w = _norm(wanted).replace(" ", "")
    for c in candidates:
        c = _norm(c).replace(" ", "")
        if c and (c == w or c == f"{w}s" or f"{c}s" == w):
            return True
    return False


_SLOT_WORDS = {
    "body armour": "body",
    "body armor": "body",
    "chest": "body",
    "helm": "helmet",
    "tower shield": "shield",
    "crest shield": "shield",
    "targe": "shield",
    "buckler": "shield",
    "quarterstaff": "staff",
}
_WEAPON_SLOTS = frozenset(
    ("mace", "staff", "sword", "bow", "wand", "sceptre", "spear", "crossbow", "talisman", "dagger")
)
# Slot words that name one class of a slot with several.
_SLOT_CLASSES = {
    "one hand mace": "One Hand Mace",
    "two hand mace": "Two Hand Mace",
    "one hand sword": "One Hand Sword",
    "two hand sword": "Two Hand Sword",
    "tower shield": "TowerShield",
    "crest shield": "CrestShield",
    "targe": "Targe",
    "buckler": "Buckler",
    "quarterstaff": "Warstaff",
}


def resolve_unique_slot(wanted: str, uniques: Iterable[Dict[str, Any]]) -> Tuple[Set[str], str]:
    """(slots, item class or "") for a slot word: "Body Armour", "helmets", "weapon".

    Raises ValueError with the known slots when the word is none of them.
    """
    known = {str(u.get("slot")).lower() for u in uniques if u.get("slot")}
    word = _norm(wanted).replace("handed", "hand")
    for text in (word, word[:-1] if word.endswith("s") else word):
        if text in known:
            return {text}, ""
        if text == "weapon":
            return set(_WEAPON_SLOTS & known), ""
        slot = _SLOT_WORDS.get(text) or text.replace("one hand ", "").replace("two hand ", "")
        if slot in known:
            return {slot}, _SLOT_CLASSES.get(text, "")
    raise ValueError(
        f"unknown slot '{wanted}'. Use weapon, a class such as 'Two Hand Mace', "
        f"or one of: {', '.join(sorted(known))}"
    )


def base_classes_by_name(base_items: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """Lowercase base name -> item class."""
    return {(b.get("name") or "").lower(): b.get("item_class") or "" for b in base_items.values()}


def current_unique_mods(record: Dict[str, Any]) -> List[str]:
    """Mod lines for the record's current variant, markup stripped.

    PoB-style lines carry ``{variant:1,2}`` prefixes indexing ``variants``
    (1-based); the current variant is the one labelled "Current" (else last).
    """
    variants = record.get("variants") or []
    current = None
    if variants:
        current = next(
            (i + 1 for i, v in enumerate(variants) if str(v).lower() == "current"),
            len(variants),
        )
    out = []
    for line in record.get("mods") or []:
        m = _VARIANT_TAG.match(line)
        if m and current is not None:
            if str(current) not in m.group(1).split(","):
                continue
        cleaned = _ANY_TAG.sub("", line).strip()
        if cleaned:
            out.append(cleaned)
    return out


def _base_record(item_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
    rec = {
        "kind": "base",
        "id": item_id,
        "name": item.get("name") or item_id.split("/")[-1],
        "item_class": item.get("item_class") or "",
        "item_class_name": item.get("item_class_name") or "",
        "base_type": item.get("base_type") or "",
        "width": item.get("width") or 1,
        "height": item.get("height") or 1,
        "drop_level": item.get("drop_level") or 0,
        "tags": item.get("tags") or [],
        "implicit_mods": item.get("implicit_mods") or [],
    }
    for key in ("armour", "weapon", "block", "requirements"):
        if item.get(key):
            rec[key] = item[key]
    return rec


def _unique_record(unique: Dict[str, Any], base_by_name: Dict[str, Dict]) -> Dict[str, Any]:
    base_name = unique.get("base") or ""
    base = base_by_name.get(base_name.lower(), {})
    return {
        "kind": "unique",
        "id": unique.get("name", ""),
        "name": unique.get("name", ""),
        "base_name": base_name,
        "item_class": base.get("item_class") or "",
        "item_class_name": base.get("item_class_name") or "",
        "slot": unique.get("slot") or "",
        "width": base.get("width") or 1,
        "height": base.get("height") or 1,
        "drop_level": base.get("drop_level") or 0,
        "mods": current_unique_mods(unique),
        "grants_skill": unique.get("grants_skill"),
        "confirmed_in_game_data": unique.get("confirmed_in_game_data"),
    }


def _rank(query_n: str, tokens: List[str], name: str, haystack: str) -> Optional[int]:
    """Lower = better. None = no match.

    0 exact name, 1 name prefix, 2 name substring, 3 all tokens in name,
    4 all tokens anywhere (class, base, id, slot).
    """
    name_n = _norm(name)
    if name_n == query_n:
        return 0
    if name_n.startswith(query_n):
        return 1
    if query_n in name_n:
        return 2
    if all(t in name_n for t in tokens):
        return 3
    if all(t in haystack for t in tokens):
        return 4
    return None


_BY_MODS = 5


def _mods_rank(asked: StatQuery, query: str, mods: List[str]) -> Optional[int]:
    """5 a mod has every word of the query, 6 all but "increased", "more" ..., else None."""
    if any(says(query, mod) or asked.is_stat(mod, reworded=True) for mod in mods):
        return _BY_MODS
    if asked.amounts and any(asked.rank(mod) is not None for mod in mods):
        return _BY_MODS + 1
    return None


def search_items(
    query: str,
    filters: Optional[Dict[str, Any]],
    base_items: Dict[str, Dict[str, Any]],
    uniques: Iterable[Dict[str, Any]],
    limit: Optional[int] = DEFAULT_LIMIT,
) -> List[Dict[str, Any]]:
    """Search base items + uniques by name/class/base.

    Args:
        query: free text; case/punctuation-insensitive, multi-word = AND.
        filters: optional ``item_class`` (e.g. "Targe", "Tower Shield"),
            ``rarity`` ("unique" -> uniques only; "normal"/"magic"/"rare"/"base"
            -> bases only), ``slot`` (uniques' slot, e.g. "boots").
        base_items: id -> canonical base-item record (FreshDataProvider).
        uniques: canonical unique records (FreshDataProvider).
        limit: max results returned (None = all).

    Returns:
        Ranked list of records, each with ``kind`` = "base" | "unique".

    Raises:
        ValueError: empty/oversized query or unknown rarity filter.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if len(query) > MAX_QUERY_LENGTH:
        raise ValueError(f"query too long (max {MAX_QUERY_LENGTH} characters)")
    filters = filters if isinstance(filters, dict) else {}

    query_n = _norm(query)
    tokens = query_n.split()
    if not tokens:
        raise ValueError("query must contain letters or digits")

    asked = StatQuery(query)
    kinds = {"base", "unique"}
    rarity = str(filters.get("rarity") or "").strip().lower()
    if rarity:
        if rarity not in _RARITY_KINDS:
            raise ValueError(
                f"unknown rarity filter '{rarity}' (use: {', '.join(sorted(_RARITY_KINDS))})"
            )
        kinds = _RARITY_KINDS[rarity]
    item_class = str(filters.get("item_class") or "").strip()
    slots: Set[str] = set()
    if str(filters.get("slot") or "").strip():
        uniques = list(uniques)
        slots, slot_class = resolve_unique_slot(str(filters["slot"]), uniques)
        item_class = item_class or slot_class

    hits: List[tuple] = []

    if "base" in kinds and not slots:
        for item_id, item in base_items.items():
            # Currency, gems and the like have no normal/magic/rare version.
            if rarity in ("normal", "magic", "rare"):
                if item.get("item_class") not in EQUIPMENT_CLASSES:
                    continue
            if item_class and not _class_matches(
                item_class, item.get("item_class", ""), item.get("item_class_name", "")
            ):
                continue
            name = item.get("name") or ""
            # Game-flagged internal rows ("[DNT-UNUSED] ...") aren't player-facing.
            if name.startswith("[DNT"):
                continue
            haystack = _norm(
                " ".join(
                    [name, item_id, item.get("item_class", ""), item.get("item_class_name", "")]
                )
            )
            rank = _rank(query_n, tokens, name, haystack)
            if rank is not None:
                hits.append(
                    (rank, 0, item.get("drop_level", 0) <= 0, name, _base_record(item_id, item))
                )

    if "unique" in kinds:
        base_by_name: Dict[str, Dict] = {}
        for b in base_items.values():
            key = (b.get("name") or "").lower()
            if not key:
                continue
            # Prefer the droppable row when several share a display name.
            cur = base_by_name.get(key)
            if cur is None or ((cur.get("drop_level") or 0) <= 0 < (b.get("drop_level") or 0)):
                base_by_name[key] = b
        for u in uniques:
            rec = _unique_record(u, base_by_name)
            if item_class and not _class_matches(
                item_class, rec["item_class"], rec["item_class_name"]
            ):
                continue
            if slots and _norm(rec["slot"]) not in slots:
                continue
            haystack = _norm(
                " ".join(
                    [
                        rec["name"],
                        rec["base_name"],
                        rec["slot"],
                        rec["item_class"],
                        rec["item_class_name"],
                        "unique",
                    ]
                )
            )
            rank = _rank(query_n, tokens, rec["name"], haystack)
            if rank is None:
                rank = _mods_rank(asked, query, rec["mods"])
            if rank is not None:
                # Uniques sort ahead of bases at equal rank (-1 vs 0 tie-break).
                hits.append((rank, -1, False, rec["name"], rec))

    # Items found by what their mods say count only when no item is called that.
    if hits:
        best = min(hit[0] for hit in hits)
        hits = [hit for hit in hits if hit[0] == best or hit[0] < _BY_MODS and best < _BY_MODS]
        if best >= _BY_MODS:
            for hit in hits:
                lines = hit[4]["mods"]
                hit[4]["matched_mods"] = [
                    line for line in lines if _mods_rank(asked, query, [line]) == best
                ]
    hits.sort(key=lambda h: (h[0], h[1], h[2], h[3].lower()))
    # Collapse duplicate display rows (same kind/name/class, e.g. legacy gem
    # copies); the sort above already put the droppable row first.
    seen = set()
    results = []
    for h in hits:
        rec = h[4]
        key = (rec["kind"], rec["name"].lower(), rec["item_class"])
        if key in seen:
            continue
        seen.add(key)
        results.append(rec)
    return results if limit is None else results[: max(1, int(limit))]


def format_search_results(query: str, results: List[Dict[str, Any]], shown: int = 10) -> str:
    """Render search results as markdown for the MCP response."""
    if not results:
        return f"No items found matching '{query}'"
    lines = [f"Found {len(results)} items matching '{query}':\n"]
    if results[0].get("matched_mods"):
        count = f"{len(results)} unique item{'s have' if len(results) > 1 else ' has'}"
        lines = [
            f"No item is called '{query}'. {count} it in the mods "
            "(`search_mods_by_stat` lists the mods of other items, `find_stat_sources` "
            "everything that gives a stat):\n"
        ]
        if not any(says(query, line) for item in results for line in item["matched_mods"]):
            lines.append(loose_note(query))
    for item in results[:shown]:
        cls = item.get("item_class_name") or item.get("item_class") or "Unknown"
        size = f"{item.get('width', 1)}x{item.get('height', 1)}"
        if item["kind"] == "unique":
            lines.append(
                f"- **{item['name']}** (Unique {item.get('base_name') or 'item, base unknown'})"
            )
            lines.append(
                f"  Class: {cls}" + (f" | Slot: {item['slot']}" if item.get("slot") else "")
            )
            if item.get("grants_skill"):
                lines.append(f"  Grants: {item['grants_skill']}")
            matched = item.get("matched_mods", [])
            mods = matched + [mod for mod in item.get("mods", []) if mod not in matched]
            for mod in mods[:4]:
                lines.append(f"  * {mod}")
            if len(mods) > 4:
                lines.append(f"  * ... (+{len(mods) - 4} more, see `inspect_unique`)")
        else:
            lines.append(f"- **{item['name']}**")
            detail = f"  Class: {cls} | Size: {size}"
            if item.get("drop_level", 0) > 0:
                detail += f" | Drop Level: {item['drop_level']}"
            lines.append(detail)
            arm = item.get("armour") or {}
            defs = [
                f"{label} {arm[k]}"
                for k, label in (
                    ("armour", "Armour"),
                    ("evasion", "Evasion"),
                    ("energy_shield", "ES"),
                )
                if arm.get(k)
            ]
            if item.get("block"):
                defs.append(f"Block {item['block']}%")
            if defs:
                lines.append("  " + ", ".join(defs))
            wpn = item.get("weapon") or {}
            if wpn.get("damage_max"):
                aps = 1000 / wpn["attack_time_ms"] if wpn.get("attack_time_ms") else 0
                lines.append(
                    f"  Damage {wpn.get('damage_min', 0)}-{wpn['damage_max']}"
                    + (f" | {aps:.2f} APS" if aps else "")
                    + (f" | Crit {wpn['crit_chance']}%" if wpn.get("crit_chance") else "")
                )
            if item.get("implicit_mods"):
                lines.append(f"  Implicit mods: {', '.join(item['implicit_mods'])}")
        lines.append("")
    if len(results) > shown:
        lines.append(
            f"... and {len(results) - shown} more results (narrow with filters.item_class / filters.rarity)"
        )
    lines.append("\n*Source: data/game/base_items + data/game/uniques (FreshDataProvider)*")
    return "\n".join(lines)
