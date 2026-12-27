"""find_stat_sources against gear worn in real player builds (local only).

Skipped unless the private build codes are present; see test_real_builds_local.py.
Messages name a build by its position in the file, never by character.
"""

import xml.etree.ElementTree as ET

from test_real_builds_local import CODES_FILE, _decode, pytestmark  # noqa: F401

from src.config import DATA_DIR
from src.item_mod_rules import get_item_mod_rules, split_numbers
from src.pob.importer import PoBImporter
from src.stat_sources import _FLASKS_AND_CHARMS, get_stat_sources


def test_stats_on_worn_rares_are_found_on_that_item_type():
    rules = get_item_mod_rules(DATA_DIR)
    names = [*rules.item_classes(), *_FLASKS_AND_CHARMS]
    classes = [(name, rules.find_item(name)) for name in names]
    affix_words = {split_numbers(line).words for lines in rules.text.values() for line in lines}
    checked, missing, answers = 0, [], {}
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]
    for position, code in enumerate(codes, 1):
        for item in PoBImporter().import_xml_sync(ET.tostring(_decode(code), "unicode"))["items"]:
            if item["rarity"] not in ("Rare", "Magic"):
                continue
            worn = rules.find_item(item["base_type"])
            own = {
                name
                for name, kind in classes
                if kind.domain == worn.domain and set(worn.tag_sets) & set(kind.tag_sets)
            }
            for line in item["mods"]:
                words = split_numbers(line).words
                if words not in affix_words:
                    continue  # granted skills and the like
                checked += 1
                if words not in answers:
                    answers[words] = get_stat_sources().find(words).sections
                where = " ".join(s.label for s in answers[words]["items"])
                bases = answers[words]["bases"]
                if not any(name in where for name in own) and not bases:
                    missing.append((position, words))
    assert checked > 3000
    # Runes, essences and alloys put stats on items that never roll them
    assert len(missing) < checked * 0.05, missing[:12]
