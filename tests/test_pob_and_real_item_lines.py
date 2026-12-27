"""get_mod_tiers on lines copied from real items.

Checked once against 270 rare items for sale, whose listings name each mod and its tier.
The lines below are of the kinds that were marked wrong or not at all.
"""

import re
from pathlib import Path

import pytest

from src.item_mod_rules import get_item_mod_rules, load_mods, roll_range
from src.mod_tiers import describe_mod_tiers

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture(scope="module")
def tiers():
    rules = get_item_mod_rules(DATA_DIR)
    mods = load_mods(DATA_DIR / "game" / "mods" / "mods.json")
    mods = mods.get("mods", mods)
    mods = mods if isinstance(mods, list) else list(mods.values())
    return lambda line, item: describe_mod_tiers(rules, mods, line, item)


def _marked(text, mark):
    return [row for row in text.splitlines() if row.startswith("| T") and f"<- {mark}" in row]


@pytest.mark.parametrize(
    "line, item, tier, name",
    [
        ("Adds 3 to 5 Physical Damage to Attacks", "Vaal Mitts", "T8", "Burnished"),
        ("12% increased Attack Speed", "Vaal Mitts", "T2", "of Mastery"),
        ("20% increased Cast Speed", "Druidic Focus", "T3", "of Sortilege"),
        (
            "8% additional Physical Damage Reduction",
            "Vaal Tower Shield",
            "T1",
            "of the Conservator",
        ),
        ("Adds 13 to 27 Physical Damage", "Skullcrusher Quarterstaff", "T5", None),
    ],
)
def test_a_line_worded_like_its_mod_id_is_marked(tiers, line, item, tier, name):
    text = tiers(line, item)
    rows = _marked(text, "this one") + _marked(text, "possible")
    assert any(row.startswith(f"| {tier} ") and (name or "") in row for row in rows), text


@pytest.mark.parametrize(
    "line, item, names",
    [
        ("90% increased Armour", "Guardian Greathelm", ("Thickened", "Urchin's")),
        ("+111 to maximum Mana", "Cryptic Crown", ("Gentian", "Swordfish's")),
        ("22% increased Rarity of Items found", "Prismatic Ring", ("Magpie's", "of Raiding")),
    ],
)
def test_a_number_two_mods_can_add_up_to_is_not_called_certain(tiers, line, item, names):
    text = tiers(line, item)
    assert not _marked(text, "this one")
    assert any(all(name in row for name in names) for row in text.splitlines() if row[:2] == "- ")
    assert "Hold Alt" in text


def test_a_sum_no_single_mod_reaches_says_so(tiers):
    assert "No single mod rolls this number" in tiers(
        "101% increased Evasion Rating", "Freebooter Cap"
    )


def test_one_number_in_two_lists_is_only_possible(tiers):
    text = tiers("13% increased Rarity of Items found", "Death Mask")
    assert len(_marked(text, "possible")) == 2 and not _marked(text, "this one")


def test_a_line_with_one_origin_stays_certain(tiers):
    text = tiers("+62 to maximum Mana", "Stellar Amulet")
    assert len(_marked(text, "this one")) == 1 and "added together" not in text


def test_plain_words_get_no_sums(tiers):
    text = tiers("increased armour", "Guardian Greathelm")
    assert "added together" not in text and not re.search("<- ", text)


def test_roll_range():
    assert roll_range("(27-32)% increased Armour") == (27, 32)
    assert roll_range("8% increased Armour") == (8, 8)
    assert roll_range("Adds (1-2) to 3 Damage") is None
