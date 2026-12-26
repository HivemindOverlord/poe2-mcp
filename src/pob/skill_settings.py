"""PoB skill-group and gem settings that have no field of their own in import_pob.

PoB saves about thirty optional settings per gem and group: which weapon sets a
group works with, the chosen minion and its skill, the skill part, corruption,
stat sets, ... import_pob keeps the ones that differ from PoB's defaults under
"pob_attributes" (and nested elements under "pob_elements"); export_pob writes
them back, so PoB calculates the same build again.
Attribute names: PoB src/Classes/SkillsTab.lua, LoadSkill and Save.
"""

import xml.etree.ElementTree as ET
from typing import Any, Dict, List

# Value PoB assumes, or gives every new gem/group, so not worth repeating
GROUP_DEFAULTS = {
    "set1": "true",
    "set2": "true",
    "set3": "true",
    "mainActiveSkillCalcs": "1",
}
GEM_DEFAULTS = {
    "count": "1",
    "enableGlobal1": "true",
    "enableGlobal2": "true",
    "corrupted": "false",
    "corruptLevel": "0",
}

GROUP_ATTRIBUTES = frozenset(GROUP_DEFAULTS) | {
    "groupCount",
    "skillPart",
    "removed",
    "removedSource",
    "removedSlot",
    "removedSkillId",
}
GEM_ATTRIBUTES = (
    frozenset(GEM_DEFAULTS)
    | {"variantId", "note", "skillMinion", "skillMinionCalcs"}
    | {
        f"{name}{suffix}"
        for name in (
            "statSetIndex",
            "skillPart",
            "skillStageCount",
            "skillMineCount",
            "skillMinionItemSet",
            "skillMinionSkill",
        )
        for suffix in ("", "Calcs")
    }
)
GEM_ELEMENTS = frozenset(
    {
        "StatSetIndex",
        "StatSetCalcsIndex",
        "MinionSkillIndexLookup",
        "MinionSkillIndexLookupCalcs",
        "MinionSkillIndexMap",
    }
)


def _kept(elem: ET.Element, known: frozenset, defaults: Dict[str, str]) -> Dict[str, str]:
    """Known attributes PoB really set ("nil" is Lua for unset), minus defaults."""
    return {
        key: value
        for key, value in elem.attrib.items()
        if key in known and value != "nil" and value != defaults.get(key)
    }


def group_attributes(skill: ET.Element) -> Dict[str, str]:
    kept = _kept(skill, GROUP_ATTRIBUTES, GROUP_DEFAULTS)
    # Older files have no set3; PoB then switches it off if set 1 or 2 is off
    if "set3" not in skill.attrib and {"set1", "set2"} & kept.keys():
        kept["set3"] = "false"
    return kept


def gem_attributes(gem: ET.Element) -> Dict[str, str]:
    kept = _kept(gem, GEM_ATTRIBUTES, GEM_DEFAULTS)
    # PoB reads a missing enableGlobal2 as off, unlike every new gem
    if gem.get("enableGlobal2") != "true":
        kept["enableGlobal2"] = "false"
    if gem.get("enableGlobal1") == "nil":
        kept["enableGlobal1"] = "false"
    return kept


def read_elements(parent: ET.Element) -> List[Dict[str, Any]]:
    """Nested gem elements (stat sets, minion stat sets) as plain data."""
    found = []
    for child in parent:
        if child.tag in GEM_ELEMENTS:
            entry: Dict[str, Any] = {"tag": child.tag, "attributes": dict(child.attrib)}
            children = read_elements(child)
            if children:
                entry["children"] = children
            found.append(entry)
    return found


def write_attributes(
    elem: ET.Element, saved: Any, known: frozenset, defaults: Dict[str, str]
) -> None:
    """Set the defaults, then every known saved attribute."""
    for key, value in {**defaults, **(saved if isinstance(saved, dict) else {})}.items():
        if key in known and value is not None:
            elem.set(key, str(value).lower() if isinstance(value, bool) else str(value))


def write_elements(parent: ET.Element, saved: Any) -> None:
    for entry in saved if isinstance(saved, list) else []:
        if isinstance(entry, dict) and entry.get("tag") in GEM_ELEMENTS:
            child = ET.SubElement(parent, entry["tag"])
            for key, value in (entry.get("attributes") or {}).items():
                child.set(str(key), str(value))
            write_elements(child, entry.get("children"))
