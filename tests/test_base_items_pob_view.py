"""inspect_base_item must show what the in-game tooltip shows.

Expected values were read from Path of Building 1.0 (commit 76a451c47,
src/Data/Bases) and agree with the game tables.
"""

import asyncio

import pytest

from src.base_item_view import find_base_items, load_details
from src.data.fresh_data_provider import get_fresh_data_provider
from src.mcp_server import PoE2BuildOptimizerMCP


def _inspect(*names):
    async def run():
        server = PoE2BuildOptimizerMCP()
        try:
            return [
                (await server._handle_inspect_base_item({"item_name": name}))[0].text
                for name in names
            ]
        finally:
            await server.cleanup()

    return asyncio.run(run())


@pytest.mark.parametrize(
    "name,expected",
    [
        (
            "Vampiric Longsword",
            [
                "**Requires:** Level 9, 14 Str, 11 Dex",
                "**Damage:** 15-25 Physical",
                "**Attacks per Second:** 1.25",
                "- Leeches (8-12)% of Physical Damage as Life",
            ],
        ),
        # A hidden implicit turns part of the damage into an element.
        ("Voltfang Talisman", ["**Damage:** 17-99 Physical, 7-42 Lightning"]),
        # Another one adds damage on top.
        ("Crackling Quarterstaff", ["**Damage:** 6-23 Physical, 1-35 Lightning"]),
        ("Omen Sceptre", ["**Spirit:** 100", "**Grants Skill:** Level (1-20) Malice"]),
        # Meta gems have levels too.
        ("Dueling Wand", ["**Grants Skill:** Level (1-20) Spellslinger"]),
        ("Ultimate Life Flask", ["**Recovers:** 920 Life over 3s", "uses 10 of 75"]),
        (
            "Thawing Charm",
            ["**Effect for 3s:** Immune to Freeze", "- Used when you become Frozen"],
        ),
        (
            "Linen Belt",
            [
                "- Has (1-2) Charm Slots (1 below item level 30)",
                "- (30-40)% increased Mana Recovery from Flasks",
            ],
        ),
        (
            "Explorer Armour",
            ["**Armour:** 149", "**Evasion:** 132", "**Movement Speed Penalty:** 4%"],
        ),
    ],
)
def test_tooltip_values(name, expected):
    (text,) = _inspect(name)
    assert text.startswith(f"# {name}\n")
    for line in expected:
        assert line in text


def test_converted_and_added_damage_of_one_element_add_up():
    details = load_details()[
        "Metadata/Items/Weapons/TwoHandWeapons/Crossbows/FourCrossbowVerisium3"
    ]
    assert details["weapon_damage"] == {"physical": [4, 40], "lightning": [25, 297]}


def test_part_of_a_name_lists_the_matching_equipment():
    (text,) = _inspect("sword")
    assert "base items match 'sword'" in text.split("\n")[0]
    assert "Bastard Sword" in text
    assert "Electroshock Scroll" not in text


def test_items_sharing_a_name_are_all_shown_and_reachable_by_id():
    first, second = _inspect("Two-Stone Ring", "Metadata/Items/Rings/FourRing13b")
    assert "Fire and Cold Resistances" in first
    assert "Fire and Lightning Resistances" in first
    assert "Cold and Lightning Resistances" in first
    assert second.startswith("# Two-Stone Ring\n")
    assert "- +(12-16)% to Fire and Lightning Resistances" in second


def test_unknown_item_is_reported():
    (text,) = _inspect("Not A Real Base")
    assert "Base Item Not Found" in text


def test_every_equippable_base_that_needs_details_has_them():
    bases = get_fresh_data_provider().get_all_base_items()
    details = load_details()
    missing = [
        item["name"]
        for item_id, item in bases.items()
        if item.get("item_class") in ("Sceptre", "LifeFlask", "ManaFlask", "Belt")
        and (item.get("drop_level") or 0) > 1
        and not item["name"].startswith("[DNT")
        and item_id not in details
    ]
    assert missing == []
    matches, exact = find_base_items("  vampiric   LONGSWORD ", bases)
    assert exact and matches[0][1]["name"] == "Vampiric Longsword"
