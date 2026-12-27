"""Older gem names -> today's names.

Two sources, both game files:
  * RENAMED_SINCE_0_5: gems whose id is the same in the 0.5 and 1.0 data but whose name changed.
  * The ids themselves. They keep the name a gem had when it was made: Concentrated Area is
    still "SupportConcentratedEffectPlayer", Fire Attunement's item "SupportGemFireInfusion".

Players, guides and language models still use these names. They are only suggested, never
replaced silently.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List

RENAMED_SINCE_0_5 = {
    "Accelerated Growth II": "Malignant Growth",
    "Ambush": "Find Weakness",
    "Ammo Conservation III": "Measured Ammo Conservation",
    "Bidding III": "Master's Will",
    "Blind I": "Surprise Attack",
    "Blind II": "Blinding Potency",
    "Brutality III": "Pure Brutality",
    "Crescendo III": "Ancestral Crescendo",
    "Elemental Armament III": "Elemental Confluence",
    "Empowered Sparks I": "Charged Sparks",
    "Eternal Flame III": "Inferno",
    "Flamepierce": "Innocence's Ambition",
    "Freezefork": "Sin's Lament",
    "Fresh Clip II": "Rapid Clip",
    "Inexorable Critical II": "Avowed Inexorable Critical",
    "Inhibitor": "Charge Inhibitor",
    "Jagged Ground II": "Tectonic Ground",
    "Mirage Archer": "Projected Mirage",
    "Nova Projectiles II": "Burst Nova",
    "Overcharge": "Overamplification",
    "Profanity II": "Pervasive Profanity",
    "Projectile Acceleration II": "Phasing",
    "Projectile Acceleration III": "Ballistics",
    "Projectile Deceleration I": "Heavy Projectiles I",
    "Projectile Deceleration II": "Heavy Projectiles II",
    "Rapid Attacks III": "Frantic Rapid Attacks",
    "Rapid Casting III": "Shifting Rapid Casting",
    "Refraction III": "Subjugation",
    "Remnant Potency II": "Remnant Resonance",
    "Rupture": "Compound Fracture",
    "Stun III": "Relentless Stun",
    "Swift Affliction III": "Acute Affliction",
    "Upheaval II": "Seismic Upheaval",
}

_NUMERAL = re.compile(r"(?i)\s+(one|two|three|four|five|[1-5]|i{1,3}|iv|v)$")
_WORD_BREAK = re.compile(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[A-Z][a-z])")


def without_tier(name: str) -> str:
    return _NUMERAL.sub("", name.strip())


def name_in_id(identifier: str) -> str:
    """'SupportConcentratedEffectPlayer' -> 'Concentrated Effect'."""
    text = re.sub(r"^.*(?:SupportGem|SkillGem)", "", identifier or "")
    text = re.sub(r"^Support|Player.*$|Support$", "", text)
    return without_tier(_WORD_BREAK.sub(" ", text))


def older_names(ids_and_names: Iterable[tuple]) -> Dict[str, List[str]]:
    """Older name in lower case -> today's names, from (id, name) pairs."""
    pairs = [(identifier, name) for identifier, name in ids_and_names if identifier and name]
    today = {name for _, name in pairs}
    in_use = {without_tier(name).lower() for name in today}
    found: Dict[str, List[str]] = {}

    def add(old: str, new: str) -> None:
        names = found.setdefault(old.lower(), [])
        if new in today and new not in names:
            names.append(new)

    for old, new in RENAMED_SINCE_0_5.items():
        add(old, new)
        if without_tier(old).lower() not in in_use:
            add(without_tier(old), new)
    for identifier, name in pairs:
        old = name_in_id(identifier)
        if len(old) > 2 and old.lower() not in in_use:
            add(old, name)
    for old, new in RENAMED_SINCE_0_5.items():  # an exact rename beats what ids suggest
        if new in today:
            found[old.lower()] = [new]
    return {old: sorted(names) for old, names in found.items() if names}


def support_pairs(records: Dict[str, Dict[str, Any]]) -> List[tuple]:
    """(id, name) pairs of support_gems.json; both the effect and the item have an id."""
    return [
        (identifier, record.get("gem_name"))
        for effect_id, record in records.items()
        for identifier in (effect_id, record.get("base_item_id"))
    ]


def skill_pairs(records: Iterable[Dict[str, Any]]) -> List[tuple]:
    """(id, name) pairs of the active and meta gems in skill_gems.json."""
    return [
        ((gem.get("granted_effect") or {}).get("effect_id"), gem.get("name"))
        for gem in records
        if gem.get("gem_type") != "Support"
    ]
