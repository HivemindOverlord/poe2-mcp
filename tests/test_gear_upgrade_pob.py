"""
pob_find_gear_upgrade must propose items that can exist in the game.

Found by running every search mode on real 1.0 builds in headless PoB: re-rolled rares went
over 3 prefixes / 3 suffixes, new items inherited the old item's corruption, and the
"ceiling" could be worse than it had to be. Runs without PoB (toy data and fake client).
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest
from test_gear_upgrade import (  # noqa: F401 - fixtures are used by name
    FOCUS_ITEM,
    RING_ITEM,
    FakeClient,
    build_xml,
    data,
    data_dir,
    make_measurer,
)

from src.optimizer import gear_upgrade as gu

AFFIXES = gu.parse_affix_shapes(
    "\n".join(
        f'\t["{k}"] = {{ type = "{typ}", affix = "x", {lines}, statOrder = {{ 1 }}, level = 1 }},'
        for k, (typ, lines) in enumerate(
            [
                ("Prefix", '"(1-9)% increased Physical Damage"'),
                ("Prefix", '"(1-9)% increased Physical Damage", "+(1-9) to Accuracy Rating"'),
                ("Suffix", '"+(1-9) to Accuracy Rating"'),
                ("Prefix", '"+(1-9) to maximum Life"'),
                ("Suffix", '"+(1-9)% to Fire Resistance"'),
                ("Prefix", '"(1-9)% increased Rarity of Items found"'),
                ("Suffix", '"(1-9)% increased Rarity of Items found"'),
            ]
        )
    )
)


@pytest.mark.parametrize(
    "kept, room",
    [
        ([], (3, 3, 6)),
        (["{fractured}+5 to maximum Life"], (2, 3, 5)),
        (["{fractured}+5 to maximum Life", "{desecrated}+5% to Fire Resistance"], (2, 2, 4)),
        # one hybrid prefix, not a prefix and a suffix
        (
            ["{desecrated}5% increased Physical Damage", "{desecrated}+5 to Accuracy Rating"],
            (2, 3, 5),
        ),
        # different marks: two separate affixes
        (
            ["{fractured}5% increased Physical Damage", "{crafted}+5 to Accuracy Rating"],
            (2, 2, 4),
        ),
        # prefix or suffix, and an unknown line: only the total is certain
        (["{crafted}5% increased Rarity of Items found"], (3, 3, 5)),
        (["{desecrated}Immune to Chill"], (3, 3, 5)),
    ],
)
def test_kept_mods_take_their_affix_slots(kept, room):
    assert gu.open_affixes(kept, AFFIXES) == room


def test_corrupted_rare_cannot_be_rerolled(data):  # noqa: F811
    client = FakeClient(open_xml=build_xml({"Weapon 2": FOCUS_ITEM}))
    with pytest.raises(gu.GearSearchError, match="corrupted.*rare_ceiling"):
        gu.find_gear_upgrade(
            client,
            "Weapon 2",
            "reroll_keep_specials",
            data=data,
            measurer=make_measurer(client),
        )


OLD = """Rarity: RARE
Old Hat
Some Hat
Sockets: S S S
Rune: Good Rune
Rune: Banned Rune
Rune: Good Rune
Implicits: 4
{enchant}{rune}10% increased Armour
{enchant}+2 to Maximum Power Charges
{enchant}Allocates Honed Blade
+5 to maximum Life
Corrupted
"""


def test_new_item_leaves_the_corruption_behind():
    head, enchants = gu.socketables(OLD)
    assert head == ["Sockets: S S S", "Rune: Good Rune", "Rune: Banned Rune", "Rune: Good Rune"]
    assert enchants == ["{enchant}{rune}10% increased Armour", "{enchant}Allocates Honed Blade"]


def test_new_item_respects_socket_limit_and_banned_runes():
    head, enchants = gu.socketables(OLD, 2, lambda rune: rune != "Banned Rune")
    assert head == ["Sockets: S S", "Rune: Good Rune", "Rune: None"]
    # PoB rebuilds the rune lines from the names; the old lines would be wrong
    assert enchants == ["{enchant}Allocates Honed Blade"]


def test_unique_keeps_its_own_sockets():
    unique = {
        "name": "U",
        "base": "Some Hat",
        "header": ["Sockets: S"],
        "implicits": [],
        "explicits": ["+(1-2) to Strength"],
    }
    lines = gu.unique_item_text(unique, OLD, limit=3).splitlines()
    assert [x for x in lines if x.startswith(("Sockets", "Rune"))] == [
        "Sockets: S",
        "Rune: Good Rune",
    ]
    assert not any("Power Charges" in x for x in lines)


def test_rare_ceiling_is_a_new_item(data):  # noqa: F811
    item = FOCUS_ITEM.replace(
        "Implicits: 2\n", "Implicits: 3\n{enchant}+2 to Maximum Power Charges\n"
    )
    client = FakeClient(open_xml=build_xml({"Weapon 2": item}))
    report = gu.find_gear_upgrade(
        client, "Weapon 2", "rare_ceiling", data=data, measurer=make_measurer(client)
    )
    text = report["candidates"][0]["text"]
    assert "Power Charges" not in text and "Rune: Greater Iron Rune" in text


def _affix(name: str, typ: str = "Suffix") -> Dict[str, Any]:
    return {"type": typ, "lines": [name], "group": name}


def test_early_survival_pick_is_swapped_out_later():
    """A bare item fails the EHP rule, so EHP is picked first; the prefixes make it needless."""
    res, crit = _affix("Res"), _affix("Crit")
    life, shield = _affix("Life", "Prefix"), _affix("Shield", "Prefix")

    def measure(chosen: List[Dict]) -> Dict[str, float]:
        names = {a["lines"][0] for a in chosen}
        return {
            "CombinedDPS": 100 * (1.5 if "Crit" in names else 1) * (1.1 if "Life" in names else 1),
            "TotalEHP": 500 + 500 * ("Res" in names) + 200 * len(names & {"Life", "Shield"}),
        }

    base = {"CombinedDPS": 100, "TotalEHP": 1000}
    chosen, steps = gu._greedy(measure, [crit, life, shield, res], 2, 1, base)
    assert {a["lines"][0] for a in chosen} == {"Crit", "Life", "Shield"}
    assert steps[-1]["type"] == "Suffix instead of Res"


def test_spare_affix_goes_to_ehp():
    """No affix adds DPS: the most EHP wins instead of the first in the list."""
    ehp = {"Nothing": 0, "Some": 50, "Most": 90}
    base = {"CombinedDPS": 100, "TotalEHP": 1000}
    chosen, _ = gu._greedy(
        lambda c: {"CombinedDPS": 100, "TotalEHP": 1000 + sum(ehp[a["lines"][0]] for a in c)},
        [_affix(n) for n in ehp],
        0,
        1,
        base,
    )
    assert chosen[0]["lines"] == ["Most"]


def test_greedy_respects_the_total():
    base = {"CombinedDPS": 1, "TotalEHP": 1}
    cands = [_affix(str(n), typ) for n in range(3) for typ in ("Prefix", "Suffix")]
    chosen, _ = gu._greedy(
        lambda c: {"CombinedDPS": 1 + len(c), "TotalEHP": 1}, cands, 3, 3, base, 4
    )
    assert len(chosen) == 4


def test_weapon_set_in_use_is_named(data):  # noqa: F811
    xml = build_xml({"Weapon 1 Swap": FOCUS_ITEM}).replace(
        'activeItemSet="1"', 'activeItemSet="1" weaponSet="2"'
    )
    assert "Search 'Weapon 1 Swap'" in gu.weapon_set_note(xml, "Weapon 1")
    assert gu.weapon_set_note(xml, "Weapon 1 Swap") == ""
    assert gu.weapon_set_note(xml, "Ring 1") == ""
    assert gu.weapon_set_note(build_xml({"Weapon 1": FOCUS_ITEM}), "Weapon 1") == ""
    client = FakeClient(open_xml=xml)
    with pytest.raises(gu.GearSearchError, match="Search 'Weapon 1 Swap'"):
        gu.find_gear_upgrade(client, "Weapon 1", data=data, measurer=make_measurer(client))


def test_report_admits_no_gain_and_no_jewels(data):  # noqa: F811
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    report = gu.find_gear_upgrade(
        client, "Ring 1", "rare_ceiling", data=data, measurer=make_measurer(client)
    )
    report["base"]["dps"] = report["candidates"][0]["dps"]
    assert "No DPS gain over your current item" in gu.format_gear_report(report)
    unique_jewel = "\nRarity: UNIQUE\nOdd Jewel\nRuby\nImplicits: 0\n+1 to Strength\n"
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}, [unique_jewel]))
    report = gu.find_gear_upgrade(
        client, "", "jewel_ceiling", data=data, measurer=make_measurer(client)
    )
    assert "Nothing was searched" in gu.format_gear_report(report)


def test_time_lost_jewel_mods_go_to_passives_in_radius():
    """Without the wording PoB counts one small bonus instead of one per passive."""

    def line(key: str, stat: str, extra: str) -> str:
        return (
            f'\t["{key}"] = {{ type = "Prefix", affix = "x", "{stat}", statOrder = {{ 1 }}, '
            f'level = 1, group = "{key}", weightKey = {{ "radius_jewel", }}, '
            f"weightVal = {{ 1 }}, modTags = {{  }}, {extra}tradeHashes = {{  }} }},"
        )

    pool = gu.parse_affix_pool(
        "\n".join(
            [
                line("A", "(1-2)% increased Damage", "nodeType = 1, "),
                line("B", "(3-4)% increased Damage", "nodeType = 2, "),
                line("C", "Upgrades Radius to Large", ""),
            ]
        ),
        {"radius_jewel"},
    )
    assert pool["A"]["lines"] == [
        "Small Passive Skills in Radius also grant (1-2)% increased Damage"
    ]
    assert pool["B"]["lines"] == [
        "Notable Passive Skills in Radius also grant (3-4)% increased Damage"
    ]
    assert pool["C"]["lines"] == ["Upgrades Radius to Large"]


def test_time_lost_jewel_text_has_a_radius(data):  # noqa: F811
    """PoB ignores the mods of a radius jewel that has no "Radius:" line."""
    data.bases["Time-Lost Sapphire"] = {**data.bases["Sapphire"]}
    data.bases["Time-Lost Sapphire"]["tags"] = data.bases["Sapphire"]["tags"] | {"radius_jewel"}
    texts = {}
    for base in ("Sapphire", "Time-Lost Sapphire"):
        jewel = f"\nRarity: RARE\nOld Jewel\n{base}\nImplicits: 0\n+1 to Strength\n"
        client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}, [jewel]))
        report = gu.find_gear_upgrade(
            client, "", "jewel_ceiling", data=data, measurer=make_measurer(client)
        )
        texts[base] = report["candidates"][0]["text"]
    assert "Radius: Small" in texts["Time-Lost Sapphire"]
    assert "Radius:" not in texts["Sapphire"]
