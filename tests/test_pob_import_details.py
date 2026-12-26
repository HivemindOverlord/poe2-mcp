"""Details real 1.0 builds showed import_pob and analyze_passive_tree got wrong.

Found by importing 80 player builds and comparing every field with their XML.
The items here are made up.
"""

import json

import pytest

from src.parsers.passive_tree_resolver import PassiveTreeResolver
from src.pob.importer import PoBImporter, format_build_json


@pytest.fixture(scope="module")
def resolver():
    return PassiveTreeResolver()


def _item(text):
    return PoBImporter()._parse_item_text(text)


@pytest.mark.parametrize(
    "name,base",
    [
        ("Potent Ultimate Life Flask of the Medic", "Ultimate Life Flask"),
        ("Analyst's Silver Charm of the Foliage", "Silver Charm"),
        ("Ultimate Mana Flask", "Ultimate Mana Flask"),
        ("Zzqx of Nothing", ""),
    ],
)
def test_magic_item_base_type_comes_from_its_name(name, base):
    item = _item(f"Rarity: MAGIC\n{name}\nItem Level: 80\nImplicits: 0\n10% increased Charges")
    assert item["base_type"] == base


@pytest.mark.parametrize(
    "line,flag",
    [
        ("Corrupted", "corrupted"),
        ("Twice Corrupted", "corrupted"),
        ("Mirrored", "mirrored"),
        ("Sanctified", "sanctified"),
    ],
)
def test_item_state_is_a_field_not_a_mod(line, flag):
    text = "Rarity: RARE\nTest Loop\nSapphire Ring\nImplicits: 0\n+50 to maximum Life"
    assert flag not in _item(text)
    item = _item(f"{text}\n{line}")
    assert item[flag] is True
    assert item["mods"] == ["+50 to maximum Life"]


def test_build_json_is_valid_and_has_one_line_per_item():
    build = {"name": "x", "items": [{"id": "1"}, {"id": "2"}], "skills": [], "notes": "a\nb"}
    text = format_build_json(build)
    assert json.loads(text) == build
    assert '  {"id": "1"},\n  {"id": "2"}\n' in text


def test_item_text_is_not_repeated():
    assert "full_text" not in _item("Rarity: NORMAL\nSilver Charm\nImplicits: 0")


@pytest.mark.parametrize(
    "start,classes",
    [
        (47175, "Warrior"),
        (50459, "Huntress or Ranger"),
        (54447, "Sorceress or Witch"),
        (50986, "Duelist or Mercenary"),
        (61525, "Druid"),
        (44683, "Monk or Shadow"),
    ],
)
def test_start_node_names_every_class_that_uses_it(resolver, start, classes):
    resolver._ensure_loaded()
    # Ascendancy start nodes also touch the class start, and would name one class.
    neighbour = next(n for n in resolver._adjacency[start] if not resolver.resolve(n).ascendancy)
    # Anywhere in the list, and also when the source left the start node out.
    for nodes in ([neighbour, start], [neighbour]):
        assert resolver.analyze_build(nodes, find_recommendations=False).class_start == classes


def test_ascendancy_settles_which_class(resolver):
    def class_of(nodes, **kw):
        return resolver.analyze_build(nodes, find_recommendations=False, **kw).class_start

    knight = next(n for n in resolver.get_all_notables() if n.ascendancy == "Knight")
    assert class_of([50986, knight.node_id]) == "Duelist"
    assert class_of([50986], ascendancy="Tactician") == "Mercenary"


def test_no_start_means_no_class(resolver):
    far = next(n for n in resolver.get_all_notables() if n.name == "Strike True")
    assert resolver.analyze_build([far.node_id], find_recommendations=False).class_start is None
