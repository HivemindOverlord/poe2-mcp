"""
get_mod_tiers against Path of Building's crafting lists.

PoB numbers the best tier as Tier 1, and counts only tiers the item can roll. The
expected lists were read from headless PoB (commit 76a451c47), which agrees with
this tool on every tier of every gear base (279,363 of 279,825; the rest are two
developer-only weapons, and coins whose tiers share one level).
"""

import asyncio
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.mcp_server import PoE2BuildOptimizerMCP


@pytest.fixture(scope="module")
def tiers():
    """Ask the tool; close the server once at the end."""
    server = PoE2BuildOptimizerMCP()

    def ask(mod_base, item_type=None):
        args = {"mod_base": mod_base, "item_type": item_type}
        return asyncio.run(server._handle_get_mod_tiers(args))[0].text

    yield ask
    asyncio.run(server.cleanup())


def _rows(text):
    """[(first tier column, item level, roll, mod id)] of every table row."""
    rows = [[c.strip() for c in l.strip("|").split("|")] for l in text.splitlines()]
    return [(r[0], r[-4], r[-3], r[-1].split()[0]) for r in rows if re.fullmatch(r"T\d+|-", r[0])]


@pytest.mark.parametrize(
    "mod, item, count, best",
    [
        ("IncreasedLife", "Vile Robe", 13, "IncreasedLife13"),
        ("IncreasedLife", "Heavy Belt", 10, "IncreasedLife10"),
        ("IncreasedLife", "Ruby Ring", 8, "IncreasedLife8"),
        ("AllAttributes", "Stellar Amulet", 9, "AllAttributes9_"),
        ("LocalAddedFireDamage", "Heavy Bow", 10, "LocalAddedFireDamage10_"),
        ("AdditionalAmmo", "Runeforged Sturdy Crossbow", 2, "AdditionalAmmo2"),
        ("FlaskIncreasedRecoveryAmount", "Ultimate Life Flask", 8, "FlaskIncreasedRecoveryAmount8"),
    ],
)
def test_tiers_match_pob(tiers, mod, item, count, best):
    rows = _rows(tiers(mod, item))
    assert [r[0] for r in rows] == [f"T{n}" for n in range(1, count + 1)]
    assert rows[0][3] == best
    levels = [int(r[1]) for r in rows]
    assert levels == sorted(levels, reverse=True)


def test_added_damage_shows_both_numbers(tiers):
    assert "Adds (88-101) to (133-154) Fire Damage" in tiers("LocalAddedFireDamage", "Bow")


def test_without_an_item_each_item_type_has_its_own_numbers(tiers):
    text = tiers("IncreasedLife")
    assert "(13 tiers): Body Armour" in text and "(8 tiers): Ring" in text
    row = next(l for l in text.splitlines() if "IncreasedLife8 " in l)
    numbers = re.findall(r"T\d+", row)
    assert numbers[0] == "T6" and numbers[-1] == "T1"  # best on a Ring, sixth on a Body Armour


@pytest.mark.parametrize(
    "words, item, mod",
    [
        ("maximum life", "Boots", "IncreasedLife9"),
        ("movement speed", "Boots", "MovementVelocity6"),
        ("fire resistance", "Ring", "FireResist8"),
        ("increased evasion rating", "Body Armour", "LocalIncreasedEvasionRatingPercent"),
    ],
)
def test_plain_words_work(tiers, words, item, mod):
    assert _rows(tiers(words, item))[0][3].startswith(mod)


@pytest.mark.parametrize("line", ["+38% to Fire Resistance", "FireResist7"])
def test_a_copied_line_or_full_id_is_marked(tiers, line):
    marked = [l for l in tiers(line, "Ring").splitlines() if "<- this one" in l]
    assert len(marked) == 1 and marked[0].startswith("| T2 ") and "FireResist7" in marked[0]


def test_a_number_that_fits_two_tiers_marks_both(tiers):
    text = tiers("Adds 8 to 14 Physical Damage to Attacks", "Ring")
    marked = [l for l in text.splitlines() if "<- possible" in l]
    assert [l.split("|")[1].strip() for l in marked] == ["T3", "T4"] and "this one" not in text


def test_special_bases_are_named(tiers):
    text = tiers("LocalIncreasedEvasionRatingPercent", "Body Armour")
    assert "(8 tiers): Body Armour (other bases)" in text
    assert "(1 tier): Body Armour (Golden Plate)" in text


def test_impossible_and_unknown_requests_say_so(tiers):
    assert "cannot roll on Bow" in tiers("IncreasedLife", "Bow")
    assert "unknown item_type 'Shoe'" in tiers("IncreasedLife", "Shoe")
    assert "No mod matches" in tiers("Nonsense")
    assert "mod_base is required" in tiers(None)


def test_mods_that_never_roll_have_no_tier(tiers):
    text = tiers("EssenceLocalRuneAndSoulCoreEffect1")
    assert "no tiers" in text and "EssenceLocalRuneAndSoulCoreEffect1" in text
