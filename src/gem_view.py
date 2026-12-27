"""Gem numbers written the way the game's own tooltip shows them.

Data flow: skill_gems.json / skill_gems_v2.json records -> these helpers -> inspect_spell_gem,
inspect_support_gem and list_all_spells.
"""

from __future__ import annotations

import re
from math import floor
from typing import Any, Dict, List, Optional

ATTRIBUTES = ("str", "dex", "int")
_COST_TYPE = re.compile(r"(?P<resource>[A-Za-z]+?)(?P<percent>Percent)?(?P<rate>PerMinute)?")


def attribute_requirement(level_requirement: float, weight: int) -> int:
    """The Str, Dex or Int a skill gem needs, from its weight of 0 to 100.

    Per PoB src/Modules/CalcTools.lua, calcLib.getGemStatRequirement, commit 76a451c47.
    """
    if not weight:
        return 0
    required = floor((5 + (level_requirement - 3) * 1.7) * (weight / 100) ** 0.9 + 0.5) + 4
    return 0 if required < 8 else required


def requirement_text(level_requirement: float, weights: Optional[Dict[str, int]]) -> str:
    """'Level 36, 65 Int'; 'none' for a gem anyone can use."""
    parts = [f"Level {level_requirement:g}"] if level_requirement else []
    for attribute in ATTRIBUTES:
        needed = attribute_requirement(level_requirement, (weights or {}).get(attribute) or 0)
        if needed:
            parts.append(f"{needed} {attribute.capitalize()}")
    return ", ".join(parts) or "none"


def cost_text(cost_type: str, value: Any) -> str:
    """'Mana: 104', or '63.4 Mana per second' for a cost the files keep per minute."""
    match = _COST_TYPE.fullmatch(cost_type)
    if not match or not (match["percent"] or match["rate"]) or not isinstance(value, (int, float)):
        return f"{cost_type}: {value}"
    amount = f"{value / 60:.1f}".removesuffix(".0") if match["rate"] else f"{value:g}"
    percent = "% of" if match["percent"] else ""
    return f"{amount}{percent} {match['resource']}{' per second' if match['rate'] else ''}"


def uses_weapon_time(skill_types: List[str], cast_time: Optional[float]) -> bool:
    """True for attacks whose cast time of 1 s in the files only fills the column."""
    return "Attack" in skill_types and cast_time == 1


def add_use_details(levels: Dict[str, Dict[str, Any]], v2_levels: Any) -> None:
    """Copies the number of uses and the added attack time from the v2 record, level by level."""
    if not isinstance(v2_levels, list):
        return
    for number, extra in enumerate(v2_levels, 1):
        level = levels.get(str(number))
        if level is None or not isinstance(extra, dict):
            continue
        for key in ("storedUses", "additionalAttackTime"):
            if extra.get(key):
                level.setdefault(key, extra[key])
