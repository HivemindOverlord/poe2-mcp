"""Item mod tools follow the game's spawn, family and text rules.

Found by checking the mods worn in real 1.0 builds: 47% were missing from
get_available_mods, and validate_item_mods accepted any mod on any item.
"""

from __future__ import annotations

import pytest

from src.config import DATA_DIR
from src.item_mod_rules import ItemModRules, get_item_mod_rules, load_mods, split_numbers
from src.mcp_server import PoE2BuildOptimizerMCP


@pytest.fixture(scope="module")
def rules():
    return get_item_mod_rules(DATA_DIR)


@pytest.fixture(scope="module")
def call():
    server = PoE2BuildOptimizerMCP()

    async def run(tool, **args):
        return (await getattr(server, f"_handle_{tool}")(args))[0].text

    return run


# (item, generation type, mod family heading): each is common on real gear
ROLLS = [
    ("Boots", "SUFFIX", "FireResist"),  # tagged `armour`, not `boots`
    ("Helmet", "SUFFIX", "ColdResist"),
    ("Gloves", "PREFIX", "LocalIncreasedEnergyShieldPercent"),  # tagged `int_armour`
    ("Vile Robe", "PREFIX", "LocalIncreasedEnergyShieldPercent"),
    ("Two Hand Sword", "PREFIX", "LocalIncreasedPhysicalDamagePercent"),
    ("Quarterstaff", "PREFIX", "LocalIncreasedPhysicalDamagePercent"),
    ("Tower Shield", "SUFFIX", "FireResist"),
    ("Jewel", "PREFIX", "JewelMeleeDamage"),
    ("body_armour", "PREFIX", "IncreasedLife"),  # a raw tag still works
]


@pytest.mark.asyncio
@pytest.mark.parametrize("item, generation, family", ROLLS)
async def test_available_mods_lists_what_the_item_rolls(call, item, generation, family):
    text = await call("get_available_mods", generation_type=generation, item_class=item, limit=200)
    assert f"\n### {family}\n" in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item, generation, family",
    [
        ("Vile Robe", "PREFIX", "LocalIncreasedEvasionRatingPercent"),  # energy shield base
        ("Boots", "PREFIX", "LocalIncreasedPhysicalDamagePercent"),
        ("Jewel", "SUFFIX", "FireResist"),
        ("Wand", "SUFFIX", "FireResist"),
    ],
)
async def test_available_mods_leaves_out_what_it_cannot(call, item, generation, family):
    text = await call("get_available_mods", generation_type=generation, item_class=item, limit=200)
    assert text.startswith("# Available")
    assert f"\n### {family}\n" not in text


@pytest.mark.asyncio
async def test_validate_accepts_a_legal_rare(call):
    text = await call(
        "validate_item_mods",
        base_type="Vile Robe",
        item_level=82,
        mod_ids=[
            "LocalIncreasedEnergyShieldPercent5",
            "IncreasedLife5",
            "FireResist6",
            "ColdResist6",
            "StunThreshold5",
        ],
    )
    assert "**Valid:** YES" in text
    assert "to Fire Resistance" in text


@pytest.mark.asyncio
async def test_validate_rejects_a_mod_from_another_item(call):
    mods = ["FireResist7", "LocalIncreasedPhysicalDamagePercent8"]
    text = await call("validate_item_mods", mod_ids=mods, base_type="Boots")
    assert "**Valid:** NO" in text
    assert "LocalIncreasedPhysicalDamagePercent8 cannot roll on Boots" in text
    assert "FireResist7 cannot" not in text


@pytest.mark.asyncio
async def test_validate_uses_the_games_families(call):
    """Two different ids can share a family; the id stem does not show it."""
    pair = ["Strength5", "AbyssModArmourJewelleryAmanamuSuffixStrengthAndIntelligence"]
    text = await call("validate_item_mods", mod_ids=pair, base_type="Gold Amulet")
    assert "**Valid:** NO" in text and "'Strength' family" in text


@pytest.mark.asyncio
async def test_validate_says_what_it_did_not_check(call):
    assert "No base_type given" in await call("validate_item_mods", mod_ids=["Strength5"])
    crafted = await call("validate_item_mods", mod_ids=["EssenceBreach"], base_type="Gold Amulet")
    assert "**Valid:** YES" in crafted and "only crafting adds it" in crafted
    unknown = await call("validate_item_mods", mod_ids=["Strength5"], base_type="Hat")
    assert unknown.startswith("Error: unknown item_class 'Hat'") and "Helmet" in unknown


@pytest.mark.asyncio
async def test_a_pasted_item_line_finds_its_tier(call):
    text = await call(
        "search_mods_by_stat", stat_keyword="+38% to Cold Resistance", item_class="Boots", limit=1
    )
    assert "### ColdResist7" in text and "The rolled value fits this tier" in text
    text = await call("search_mods_by_stat", stat_keyword="increased Cast Speed", limit=1)
    assert "increased Cast Speed" in text


@pytest.mark.asyncio
async def test_search_by_id_words_still_leads_with_that_mod(call):
    text = await call("search_mods_by_stat", stat_keyword="increased life", limit=1)
    assert "### IncreasedLife1" in text


@pytest.mark.asyncio
async def test_inspect_and_tiers_show_item_text(call):
    text = await call("inspect_mod", mod_id="FireResist7")
    assert "+(36-40)% to Fire Resistance" in text
    assert "**Family:** FireResistance" in text and "armour, ring, amulet, belt" in text
    assert "+(6-10)% to Fire Resistance" in await call("get_mod_tiers", mod_base="FireResist")


def test_an_ascendancys_own_gloves_are_known(rules):
    """Flagged unmodifiable in the game data, yet worn with mods."""
    assert rules.find_item("Fists of Stone") is not None


def test_desecrated_mods_roll_on_jewels(rules):
    mods = {m["mod_id"]: m for m in load_mods(DATA_DIR / "game/mods/mods.json")["mods"]}
    mod = mods["AbyssModJewelPrefixSpellDamageEnergyShield"]
    assert rules.can_roll(mod, rules.find_item("Sapphire"))
    assert not rules.can_roll(mod, rules.find_item("Boots"))


def test_every_gear_class_offered_is_accepted(rules):
    assert {"Boots", "Quarterstaff", "Jewel", "Two Hand Mace"} <= set(rules.item_classes())
    assert all(rules.find_item(name) for name in rules.item_classes())


def test_split_numbers():
    pasted = split_numbers("+38% to Cold Resistance")
    ranged = split_numbers("+(36-40)% to Cold Resistance")
    assert (pasted.words, pasted.numbers) == ("to cold resistance", [38.0])
    assert ranged.words == pasted.words
    assert split_numbers("Adds 5 to 9 Fire Damage").numbers == [5.0, 9.0]


def test_missing_rule_files_fall_back_to_id_families(tmp_path):
    empty = ItemModRules(tmp_path)
    assert not empty.available
    assert empty.family_conflicts(["FireResist1", "FireResist2"]) == [
        ("FireResist1", "FireResist2", "FireResist")
    ]
