"""What a character of a given level can wear and use."""

from __future__ import annotations

# Character level each gem level needs, from gem level 1. The 201 rankable player skills of
# data/game/skill_gems/skill_gems_v2.json all share this table (checked by a test).
GEM_LEVEL_NEEDS = (0, 3, 6, 10, 14, 18, 22, 26, 31, 36, 41, 46, 52, 58, 64, 66, 72, 78, 84, 90)


def affix_level_cap(character_level: int, item_level: int) -> int:
    """Highest affix level on a rare that a character of this level can wear.

    A rare needs 80% of its highest affix level, rounded down (per PoB, Classes/Item.lua
    ItemClass:Craft, PathOfBuilding-PoE2 76a451c47).
    """
    return min(item_level, max(1, ((character_level + 1) * 10 - 1) // 8))


def gem_level_for(character_level: int) -> int:
    """Highest gem level a character of this level can use (attributes aside)."""
    return max(1, sum(need <= character_level for need in GEM_LEVEL_NEEDS))
