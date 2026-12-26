"""Mods worn in real player builds against the item mod rules (local only).

Skipped unless the private build codes are present; see test_real_builds_local.py.
Messages name a build by its position in the file, never by character.
"""

import collections
import xml.etree.ElementTree as ET

from test_real_builds_local import CODES_FILE, _decode, pytestmark  # noqa: F401

from src.config import DATA_DIR
from src.item_mod_rules import get_item_mod_rules, load_mods, split_numbers
from src.pob.importer import PoBImporter


def test_worn_mods_are_found_and_roll_on_the_item():
    """Pasting a line from real gear finds a mod that can be on that item."""
    rules = get_item_mod_rules(DATA_DIR)
    mods = load_mods(DATA_DIR / "game" / "mods" / "mods.json")["mods"]
    affixes = [m for m in mods if m["generation_type"] in (1, 2, 5) and m["mod_id"] in rules.text]
    by_words = collections.defaultdict(list)
    for mod in affixes:
        for line in rules.text[mod["mod_id"]]:
            by_words[split_numbers(line).words].append(mod)
    checked, missing = 0, []
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    for position, code in enumerate(codes, 1):
        for item in PoBImporter().import_xml_sync(ET.tostring(_decode(code), "unicode"))["items"]:
            if item["rarity"] not in ("Rare", "Magic"):
                continue
            kind = rules.find_item(item["base_type"])
            assert kind, position
            for line in item["mods"]:
                found = by_words.get(split_numbers(line).words)
                if not found:
                    continue  # implicits, runes and granted skills are not affixes
                checked += 1
                if not any(
                    rules.can_roll(m, kind) or not rules.is_random_roll(m["mod_id"]) for m in found
                ):
                    missing.append(position)
    assert checked > 3000
    # Runes and corruptions can show an affix's words on an item it never rolls on
    assert len(missing) < checked * 0.05, missing[:8]
