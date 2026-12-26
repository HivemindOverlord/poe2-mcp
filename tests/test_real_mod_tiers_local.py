"""Tiers of the mods worn in real player builds (local only).

Skipped unless the private build codes are present; see test_real_builds_local.py.
Messages name a build by its position in the file, never by character.
"""

import xml.etree.ElementTree as ET

from test_real_builds_local import CODES_FILE, _decode, pytestmark  # noqa: F401

from src.config import DATA_DIR
from src.item_mod_rules import get_item_mod_rules, load_mods
from src.mod_tiers import asked_mods, mod_ladders
from src.pob.importer import PoBImporter


def test_a_line_from_real_gear_gets_its_tier():
    """A worn affix line points at one tier of the item it is on."""
    rules = get_item_mod_rules(DATA_DIR)
    mods = load_mods(DATA_DIR / "game" / "mods" / "mods.json")["mods"]
    rolled = [
        m for m in mods if m["generation_type"] in (1, 2) and rules.is_random_roll(m["mod_id"])
    ]
    per_base, checked, unclear = {}, 0, []
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    for position, code in enumerate(codes, 1):
        for item in PoBImporter().import_xml_sync(ET.tostring(_decode(code), "unicode"))["items"]:
            if item["rarity"] not in ("Rare", "Magic"):
                continue
            kind = rules.find_item(item["base_type"])
            if kind.tag_sets not in per_base:
                on_item = [m for m in rolled if rules.can_roll(m, kind)]
                per_base[kind.tag_sets] = on_item, mod_ladders(rules, on_item, kind)
            on_item, ladders = per_base[kind.tag_sets]
            for line in item["mods"]:
                asked = asked_mods(rules, on_item, line)
                if not asked:
                    continue  # implicit, rune, crafted, or two mods added into one line
                checked += 1
                # The game's own ranges overlap here and there: 12 can fit two tiers
                if any(len(asked & set(ladder)) > 1 for ladder in ladders):
                    unclear.append(position)
    assert checked > 4000
    assert len(unclear) < checked * 0.03, unclear[:8]
