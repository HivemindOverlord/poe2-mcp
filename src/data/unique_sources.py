"""
Where a unique item comes from, as far as the data says.

The only record of it is in Path of Building's unique lists, in two fields:

* ``Source``: a boss that drops the item, or "No longer obtainable".
* ``League``: the league that added the item. It is no restriction: characters of the 1.0 league
  wear dozens of uniques that carry the name of a much older one.

The game files hold neither field.
"""

from __future__ import annotations

import re
from typing import Any, Dict

# In the order of sort_by "rarity".
SOURCE_TIERS = {
    "boss": "drops from a specific boss",
    "general": "no special source is recorded",
    "unknown": "no source data for this item",
    "unobtainable": "can no longer be obtained",
}
OLD_TIERS = {
    "league": "`league` is not a drop tier: the league of a unique is the one that added it, not "
    "the only one it drops in. Use the `league` option to filter by it.",
    "vendor": "`vendor` is not a drop tier: no unique has a known vendor source. The items it "
    "used to list are now `unobtainable`.",
}


def source_text(unique: Dict[str, Any]) -> str:
    """The recorded source without PoB's markup: "unique{Zarokh}" -> "Zarokh"."""
    return re.sub(r"\b\w+\{([^}]*)\}", r"\1", unique.get("source") or "")


def drop_tier(unique: Dict[str, Any]) -> str:
    """One of SOURCE_TIERS. Worked out from the fields, so older data files give it too."""
    source = source_text(unique).lower()
    if "no longer obtainable" in source:
        return "unobtainable"
    if source.startswith("drops from"):
        return "boss"
    if unique.get("mod_membership_source") != "pob2_export_mod_ids":
        return "unknown"  # not in PoB's lists, so nothing is recorded either way
    return "general"
