"""Look up base items by name and show them the way the in-game tooltip does.

Data flow:
    data/game/base_items/base_items.json         (numbers, via FreshDataProvider)
      + data/game/base_items/base_item_details.json  (implicit text, granted skills,
        elemental damage, spirit, flasks, level; extract_base_item_details_v1.py)
    -> find_base_items() / format_base_item() -> inspect_base_item
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

try:
    from .data.item_search import EQUIPMENT_CLASSES
except ImportError:
    from src.data.item_search import EQUIPMENT_CLASSES

logger = logging.getLogger(__name__)

DETAILS_PATH = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "game"
    / "base_items"
    / "base_item_details.json"
)
MAX_CHOICES = 20
Entry = Tuple[str, Dict[str, Any]]


# The game files hold three charm slot mods, but not which belts use which. PoB gives every
# belt 1-3. On 62 normal belts for sale (2026-12-27) it was 1 below item level 30, else 1-2.
POB_CHARM_SLOTS = "Has (1-3) Charm Slot"
BELT_CHARM_SLOTS = "Has (1-2) Charm Slots (1 below item level 30)"
CHARM_SLOTS_NOTE = "_The charm slot line was read off belts for sale; the game files do not say._"


@lru_cache(maxsize=1)
def load_details() -> Dict[str, Dict[str, Any]]:
    """{item id: tooltip details}; {} when the file is missing."""
    try:
        return json.loads(DETAILS_PATH.read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError) as exc:
        logger.warning(f"Base item details unavailable: {exc}")
        return {}


def _relevance(entry: Entry) -> Tuple[bool, bool, str]:
    """Items a player can equip first, then items that drop, then by name."""
    item = entry[1]
    return (
        item.get("item_class") not in EQUIPMENT_CLASSES,
        (item.get("drop_level") or 0) <= 0,
        item.get("name") or "",
    )


def find_base_items(query: str, base_items: Dict[str, Dict[str, Any]]) -> Tuple[List[Entry], bool]:
    """(matches, exact). Exact name or id first, then part of a name, then part of an id.

    Several exact matches are different items that share one name.
    """
    wanted = " ".join(query.lower().split())
    exact, by_name, by_id = [], [], []
    for item_id, item in base_items.items():
        name = (item.get("name") or "").lower()
        if wanted in (name, item_id.lower()):
            exact.append((item_id, item))
        elif wanted in name:
            by_name.append((item_id, item))
        elif wanted in item_id.lower():
            by_id.append((item_id, item))
    if exact:
        return sorted(exact, key=_relevance), True
    return sorted(by_name or by_id, key=_relevance), False


def _requirements(item: Dict[str, Any], details: Dict[str, Any]) -> str:
    needs = [f"Level {details['level']}"] if details.get("level") else []
    attributes = item.get("requirements") or {}
    needs += [f"{attributes[k]} {k.title()}" for k in ("str", "dex", "int") if attributes.get(k)]
    return ", ".join(needs) or "none"


def _weapon_lines(item: Dict[str, Any], details: Dict[str, Any]) -> List[str]:
    weapon = item["weapon"]
    damage = details.get("weapon_damage") or {
        "physical": [weapon.get("damage_min", 0), weapon.get("damage_max", 0)]
    }
    parts = [f"{low}-{high} {kind.title()}" for kind, (low, high) in damage.items() if high]
    lines = [f"**Damage:** {', '.join(parts)}"] if parts else []
    if weapon.get("attack_time_ms"):
        rate = 1000 / weapon["attack_time_ms"]
        average = sum(low + high for low, high in damage.values()) / 2
        lines.append(f"**Attacks per Second:** {rate:.2f} (base DPS {average * rate:.1f})")
    lines.append(f"**Critical Hit Chance:** {weapon.get('crit_chance', 0):g}%")
    if weapon.get("reload_time_ms"):
        lines.append(f"**Reload Time:** {weapon['reload_time_ms'] / 1000:.2f}s")
    if weapon.get("range"):
        lines.append(f"**Weapon Range:** {weapon['range'] / 10:.1f}m")
    return lines


def _armour_lines(item: Dict[str, Any]) -> List[str]:
    armour = item.get("armour") or {}
    labels = {
        "armour": "Armour",
        "evasion": "Evasion",
        "energy_shield": "Energy Shield",
        "ward": "Runic Ward",
    }
    lines = [f"**{label}:** {armour[key]}" for key, label in labels.items() if armour.get(key)]
    if item.get("block"):
        lines.append(f"**Block Chance:** {item['block']}%")
    if armour.get("movement_penalty"):
        lines.append(f"**Movement Speed Penalty:** {abs(armour['movement_penalty']) / 100:g}%")
    return lines


def _flask_lines(flask: Dict[str, Any]) -> List[str]:
    lines = []
    seconds = f"{flask.get('duration_s', 0):g}s"
    for kind in ("life", "mana"):
        if flask.get(kind):
            lines.append(f"**Recovers:** {flask[kind]} {kind.title()} over {seconds}")
    if flask.get("effect"):
        lines.append(f"**Effect for {seconds}:** {'; '.join(flask['effect'])}")
    if flask.get("charges_max"):
        lines.append(
            f"**Charges:** uses {flask.get('charges_per_use', 0)} of {flask['charges_max']}"
        )
    return lines


def implicit_lines(details: Dict[str, Any]) -> List[str]:
    """The base's implicits, with the number of charm slots belts really have."""
    lines = details.get("implicits") or []
    if not details.get("charm_slots_source"):
        return lines
    return [BELT_CHARM_SLOTS if line == POB_CHARM_SLOTS else line for line in lines]


def base_level(item_id: str, item: Dict[str, Any]) -> int:
    """The character level the base needs."""
    return load_details().get(item_id, {}).get("level") or 0


def base_summary(item_id: str, item: Dict[str, Any]) -> str:
    """What tells one base from another in a list: level, damage or defences."""
    if item.get("item_class") not in EQUIPMENT_CLASSES:
        return ""
    details = load_details().get(item_id, {})
    parts = [f"level {base_level(item_id, item)}"] if base_level(item_id, item) else []
    weapon = item.get("weapon") or {}
    if weapon.get("attack_time_ms"):
        damage = details.get("weapon_damage") or {
            "physical": [weapon.get("damage_min", 0), weapon.get("damage_max", 0)]
        }
        rate = 1000 / weapon["attack_time_ms"]
        average = sum(low + high for low, high in damage.values()) / 2
        parts.append(f"{average * rate:.1f} DPS at {rate:.2f} attacks/s")
        parts.append(f"{weapon.get('crit_chance', 0):g}% crit")
    parts += [
        line.replace("**", "").replace(":", "")
        for line in _armour_lines(item)
        if "Penalty" not in line
    ]
    if details.get("spirit"):
        parts.append(f"{details['spirit']} Spirit")
    return ", ".join(parts)


def format_base_item(item_id: str, item: Dict[str, Any]) -> str:
    """One base item as markdown, tooltip order first and internal data last."""
    details = load_details().get(item_id, {})
    lines = [
        f"# {item.get('name') or item_id}",
        "",
        f"**Item Class:** {item.get('item_class_name') or item.get('item_class') or 'unknown'}",
    ]
    if item.get("item_class") in EQUIPMENT_CLASSES:
        lines.append(f"**Requires:** {_requirements(item, details)}")
    if item.get("weapon"):
        lines += _weapon_lines(item, details)
    lines += _armour_lines(item)
    if details.get("spirit"):
        lines.append(f"**Spirit:** {details['spirit']}")
    lines += _flask_lines(details.get("flask") or {})
    implicits = implicit_lines(details)
    if implicits:
        lines.append("**Implicits:**")
        lines += [f"- {line}" for line in implicits]
    skills = details.get("grants_skills") or []
    if len(skills) == 1:
        lines.append(f"**Grants Skill:** {skills[0]}")
    elif skills:
        lines.append(f"**Grants one of these {len(skills)} skills:** {'; '.join(skills)}")
    if skills and details.get("skills_reserve_nothing"):
        lines.append("_The granted skill reserves no Spirit._")
    if details.get("charm_slots_source"):
        lines.append(CHARM_SLOTS_NOTE)
    lines += [
        "",
        f"**Size:** {item.get('width')}x{item.get('height')}",
        f"**Drop Level:** {item.get('drop_level')}",
        f"**Tags:** {', '.join(item.get('tags') or []) or 'none'}",
        f"**Implicit Mod IDs:** {', '.join(item.get('implicit_mods') or []) or 'none'}",
        f"**Internal ID:** `{item_id}`",
    ]
    if item.get("is_corrupted"):
        lines.append("**Always Corrupted:** yes")
    if item.get("unmodifiable"):
        lines.append("**Unmodifiable:** yes")
    return "\n".join(lines) + "\n"


def _one_line(item_id: str, item: Dict[str, Any]) -> str:
    """What tells this item apart from others with a similar name."""
    details = load_details().get(item_id, {})
    parts = [item.get("item_class_name") or item.get("item_class") or "unknown"]
    if details.get("level"):
        parts.append(f"level {details['level']}")
    parts += details.get("implicits") or []
    skills = details.get("grants_skills") or []
    if skills:
        parts.append(f"grants {'; '.join(skills[:3])}{' ...' if len(skills) > 3 else ''}")
    return f"- **{item.get('name')}**: {', '.join(parts)} (`{item_id}`)"


def describe_base_items(query: str, matches: List[Entry], exact: bool) -> str:
    """The tool answer: one full item, or a list to choose from."""
    if exact or len(matches) == 1:
        text = format_base_item(*matches[0])
        others = matches[1:]
        if others:
            text += f"\n## Other items named {matches[0][1].get('name')}\n"
            text += "\n".join(_one_line(*entry) for entry in others)
            text += "\n\n_Pass an internal ID to see one of them in full._\n"
        elif not exact:
            text = f"_No base item is named '{query}'. Showing the only partial match._\n\n" + text
        return text
    text = f"# {len(matches)} base items match '{query}'\n\n"
    text += "\n".join(_one_line(*entry) for entry in matches[:MAX_CHOICES])
    if len(matches) > MAX_CHOICES:
        text += f"\n- ... {len(matches) - MAX_CHOICES} more (use `list_all_base_items`)"
    return text + "\n\n_Call `inspect_base_item` again with one of these names or IDs._\n"
