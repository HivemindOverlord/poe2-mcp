"""
The short form of a parsed build that import_pob shows, and the way back.

An import of a real build took 33,000 to 55,000 characters. Half of that was said twice
(item mods are also in the item text), was PoB's own bookkeeping, or was the usual value.

    parsed build --compact()--> reply --> AI passes it, or a changed part, to another tool
        --complete()--> parsed build again, with help from the stored build if it is known
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

try:
    from .importer import PoBImporter
    from .untrusted_text import shorten
except ImportError:  # direct execution
    from src.pob.importer import PoBImporter  # type: ignore
    from src.pob.untrusted_text import shorten  # type: ignore

Part = Dict[str, Any]

VIEW_NOTE = (
    "Left out to keep this short: fields with their usual value (enabled, equipped, quality 0, "
    "no slot) and internal ids. An item's mods are in its `raw_text`. The other tools put "
    "all of it back."
)

ITEM_DEFAULTS: Part = {
    "equipped": True,
    "enabled": True,
    "weapon_set": None,
    "socket_node_id": None,
}
GROUP_DEFAULTS: Part = {
    "skill_set": "1",
    "in_active_skill_set": True,
    "is_main": False,
    "label": "",
    "source": None,
    "enabled": True,
    "slot": None,
    "include_in_full_dps": False,
}
GEM_DEFAULTS: Part = {"quality": 0, "enabled": True, "is_support": False}

# Read from raw_text again by complete(). Name, base type and flags stay for the reader.
_FROM_TEXT = ("type_line", "item_level", "rarity", "requirements", "mods")
# A hash that the game gives every item
_UNIQUE_ID = re.compile(r"^\s*Unique ID:.*\n?", re.M)
_USUAL_RANGE = 0.5  # what PoB takes when a mod has no range


def _without(part: Part, defaults: Part) -> Part:
    return {k: v for k, v in part.items() if k not in defaults or v != defaults[k]}


def _parse(raw_text: Any) -> Part:
    return PoBImporter()._parse_item_text(raw_text) if isinstance(raw_text, str) else {}


def _show_item(item: Part) -> Part:
    shown = _without(item, ITEM_DEFAULTS)
    if not isinstance(item.get("raw_text"), str):
        return shown
    text = _UNIQUE_ID.sub("", item["raw_text"])
    shown["raw_text"] = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    parsed = _parse(shown["raw_text"])
    for key in _FROM_TEXT:
        if key in shown and shown[key] == parsed.get(key):
            del shown[key]
    ranges = [r for r in item.get("mod_ranges") or [] if r.get("range") != _USUAL_RANGE]
    shown.pop("mod_ranges", None)
    return {**shown, "mod_ranges": ranges} if ranges else shown


def _show_gem(gem: Part) -> Part:
    shown = _without(gem, GEM_DEFAULTS)
    if gem.get("skill_id"):  # enough for PoB to find the gem
        shown.pop("gem_id", None)
        attributes = {
            k: v for k, v in (gem.get("pob_attributes") or {}).items() if k != "variantId"
        }
        shown.pop("pob_attributes", None)
        if attributes:
            shown["pob_attributes"] = attributes
    return shown


def _show_group(group: Part) -> Part:
    shown = _without(group, GROUP_DEFAULTS)
    if isinstance(group.get("gems"), list):
        shown["gems"] = [_show_gem(gem) for gem in group["gems"]]
    return shown


def compact(build: Part) -> Part:
    """The build as import_pob shows it."""
    shown = dict(build)
    shown["items"] = [_show_item(item) for item in build.get("items") or []]
    shown["skills"] = [_show_group(group) for group in build.get("skills") or []]
    return shorten(shown)


def _restore(given: Part, stored: Optional[Part], show: Callable[[Part], Part]) -> Part:
    """``given`` plus what was not shown of ``stored``. Fields passed back unchanged are taken
    from ``stored`` too: the shown text can be cut."""
    if stored is None:
        return dict(given)
    shown = shorten(show(stored))
    changed = {k: v for k, v in given.items() if k not in shown or v != shown[k]}
    # A field that was shown and is now gone was removed on purpose
    kept = {k: v for k, v in stored.items() if k not in shown or k in given}
    return {**kept, **changed}


def _complete_item(given: Part, stored: Optional[Part]) -> Part:
    if "raw_text" not in given:
        return given  # not from import_pob
    item = _restore(given, stored, _show_item)
    if stored is not None and item["raw_text"] != stored.get("raw_text"):
        for key in _FROM_TEXT:  # the text was edited, so read these from it
            if key not in given:
                item.pop(key, None)
    return {**ITEM_DEFAULTS, **_parse(item["raw_text"]), **item}


def _complete_gem(given: Part, stored: List[Part]) -> Part:
    same = next((gem for gem in stored if gem.get("name") == given.get("name")), None)
    if same is not None:
        stored.remove(same)
    elif any(gem.get("skill_id") == given.get("skill_id") for gem in stored):
        # Only the name was changed. PoB goes by the id first and would keep the old gem.
        given = {k: v for k, v in given.items() if k not in ("skill_id", "gem_id")}
    return {**GEM_DEFAULTS, **_restore(given, same, _show_gem)}


def _complete_group(given: Part, stored: Optional[Part]) -> Part:
    if not isinstance(given.get("gems"), list):
        return given
    gems = list((stored or {}).get("gems") or [])
    whole = [_complete_gem(gem, gems) if isinstance(gem, dict) else gem for gem in given["gems"]]
    rest = {k: v for k, v in given.items() if k != "gems"}
    if stored is not None:
        rest = _restore(rest, {k: v for k, v in stored.items() if k != "gems"}, _show_group)
    return {**GROUP_DEFAULTS, **rest, "gems": whole}


def complete(given: Part, stored: Optional[Part] = None) -> Part:
    """Undo compact() for a whole build or for the parts of it that were passed."""
    stored = stored or {}
    build = {  # long notes are shown cut
        k: stored[k] if k in stored and v == shorten(stored[k]) else v for k, v in given.items()
    }
    if isinstance(given.get("items"), list):
        items = {str(item.get("id")): item for item in stored.get("items") or []}
        build["items"] = [
            _complete_item(i, items.get(str(i.get("id")))) if isinstance(i, dict) else i
            for i in given["items"]
        ]
    if isinstance(given.get("skills"), list):

        def key(group: Part) -> tuple:
            return (str(group.get("skill_set", "1")), group.get("index"))

        groups = {key(group): group for group in stored.get("skills") or []}
        build["skills"] = [
            _complete_group(g, groups.get(key(g))) if isinstance(g, dict) else g
            for g in given["skills"]
        ]
    return build
