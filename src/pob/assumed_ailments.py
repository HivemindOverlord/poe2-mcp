"""
Ailments that a build's PoB settings assume on the enemy, whether or not the build inflicts them.

Shared builds usually have "Is the enemy Bleeding / Chilled / Ignited?" ticked. PoB then
counts every bonus against such enemies, so its DPS, and the gain of an item or support that
needs an ailment, can be far too high for a build that never inflicts it.

    build XML --assumed()--> ailments ticked
              --without()--> the same build with those ticks off, for a second measurement
              --note()--> one line for the player, naming gear that rules an ailment out
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterable, List, Optional

_ELEMENTAL = {
    "conditionEnemyIgnited": "ignited",
    "conditionEnemyBurning": "burning",
    "conditionEnemyChilled": "chilled",
    "conditionEnemyFrozen": "frozen",
    "conditionEnemyShocked": "shocked",
    "conditionEnemyElectrocuted": "electrocuted",
}
AILMENT_SETTINGS = {
    "conditionEnemyBleeding": "bleeding",
    "conditionEnemyPoisoned": "poisoned",
    **_ELEMENTAL,
}
NO_ELEMENTAL = re.compile(r"^(\{[^}]*\})*cannot inflict elemental ailments", re.I | re.M)

# A gain has to move by this many percentage points before the report mentions it.
MIN_SHIFT = 1.0


def _root(xml_text: str) -> Optional[ET.Element]:
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError:  # only PoB has to understand the build
        return None


def assumed(xml_text: str) -> List[str]:
    """The ailment settings that are ticked in the build's active config."""
    root = _root(xml_text)
    config = root.find("Config") if root is not None else None
    if config is None:
        return []
    sets = config.findall("ConfigSet")
    active = config.get("activeConfigSet")
    scope = next((s for s in sets if s.get("id") == active), config)
    ticked = {i.get("name") for i in scope.iter("Input") if i.get("boolean") == "true"}
    return [name for name in AILMENT_SETTINGS if name in ticked]


def without(xml_text: str, settings: Iterable[str] = tuple(AILMENT_SETTINGS)) -> str:
    """The build with the ailment ``settings`` removed."""
    root = ET.fromstring(xml_text)
    config = root.find("Config")
    for parent in list(config.iter()) if config is not None else ():
        for setting in parent.findall("Input"):
            if setting.get("name") in settings:
                parent.remove(setting)
    return ET.tostring(root, encoding="unicode")


def _blocking_item(xml_text: str) -> str:
    """Name of an equipped item that stops the build from inflicting elemental ailments."""
    root = _root(xml_text)
    items = root.find("Items") if root is not None else None
    if items is None:
        return ""
    active = items.get("activeItemSet")
    sets = items.findall("ItemSet")
    scope = next((s for s in sets if s.get("id") == active), items)
    worn = {slot.get("itemId") for slot in scope.iter("Slot")}
    for item in items.findall("Item"):
        text = "\n".join(line.strip() for line in (item.text or "").splitlines())
        if item.get("id") in worn and NO_ELEMENTAL.search(text):
            lines = [line for line in text.splitlines() if line]
            return lines[1] if len(lines) > 1 else "an equipped item"
    return ""


def _listed(names: List[str]) -> str:
    words = [AILMENT_SETTINGS[name] for name in names]
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def elemental_share(measure: Any, xml_text: str) -> float:
    """Part of the DPS (0-1) that rests on elemental ailments the build may inflict itself."""
    ticked = [name for name in assumed(xml_text) if name in _ELEMENTAL]
    if not ticked or _blocking_item(xml_text):
        return 0.0
    whole = measure(xml_text).get("CombinedDPS") or 0
    rest = measure(without(xml_text, ticked)).get("CombinedDPS") or 0
    return max(0.0, 1 - rest / whole) if whole else 0.0


def note(xml_text: str) -> str:
    """What the settings assume about the enemy; "" when they assume no ailment."""
    ticked = assumed(xml_text)
    if not ticked:
        return ""
    text = (
        f"The build's PoB settings assume the enemy is always {_listed(ticked)}, whether or not "
        "the build inflicts that."
    )
    blocked = [name for name in ticked if name in _ELEMENTAL]
    item = _blocking_item(xml_text) if blocked else ""
    if item:
        text += (
            f" {item} says 'Cannot inflict Elemental Ailments', so this build cannot make the "
            f"enemy {_listed(blocked)} itself."
        )
    return text


def compare(measure: Any, xml_text: str, edited: Dict[str, str]) -> Dict[str, Any]:
    """Measure the build and each ``edited`` version of it without the assumed ailments.

    Args:
        measure: build XML -> PoB outputs.
        edited: label -> build XML with the change (item, supports) made.

    Returns:
        {} when nothing is assumed, else the note, the DPS without the ailments ("dps"),
        without each one alone, and of each edited version without them (also in percent).
    """
    ticked = assumed(xml_text)
    if not ticked:
        return {}
    base = measure(without(xml_text)).get("CombinedDPS") or 0
    changes, edited_dps = {}, {}
    for label, xml in edited.items():
        dps = measure(without(xml)).get("CombinedDPS") or 0
        edited_dps[label] = round(dps)
        changes[label] = round((dps / base - 1) * 100, 1) if base and dps else None
    alone = {}
    if len(ticked) > 1:
        for name in ticked:
            dps = measure(without(xml_text, (name,))).get("CombinedDPS") or 0
            alone[AILMENT_SETTINGS[name]] = round(dps)
    return {
        "note": note(xml_text),
        "dps": round(base),
        "alone": alone,
        "changes": changes,
        "edited_dps": edited_dps,
    }


def format_comparison(
    found: Dict[str, Any], base_dps: float, gains: Dict[str, Optional[float]]
) -> List[str]:
    """Report lines; only when leaving the ailments out changes the build or a gain.

    ``gains`` holds the changes in percent with the settings as they are.
    """
    if not found:
        return []
    shifted = []
    for label, change in found["changes"].items():
        before = gains.get(label)
        if before is None or (change is not None and abs(before - change) < MIN_SHIFT):
            continue
        after = "no DPS" if change is None else f"{change:+.1f}%"
        shifted.append(f"- {label}: {before:+.1f}% becomes {after}")
    share = (found["dps"] / base_dps - 1) * 100 if base_dps else 0.0
    if not shifted and abs(share) < MIN_SHIFT:
        return []
    out = [
        "",
        f"**Assumed ailments.** {found['note']} Without that, the current build has "
        f"{found['dps']:,} DPS ({share:+.1f}%)" + (", and:" if shifted else "."),
        *shifted,
    ]
    parts = [
        f"{word} {(dps / base_dps - 1) * 100:+.1f}%"
        for word, dps in (found.get("alone") or {}).items()
        if base_dps
    ]
    if parts:
        out.append(f"Leaving out only one: {', '.join(parts)}.")
    return out + [
        "Use the lower numbers for ailments the build does not inflict. If it inflicts some of "
        "them, the truth lies in between."
    ]
