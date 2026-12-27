"""
find_stat_sources answers "where can I get more X?".

It compared the question with internal stat ids, so "maximum life" named no item at all, and it
never looked at uniques, base items or support gems by their text.
"""

import re

import pytest

from src.stat_sources import SECTIONS, format_sources, get_stat_sources
from src.stat_text_match import StatQuery, merge_rolls


def labels(question, section):
    return [source.label for source in get_stat_sources().find(question).sections[section]]


def first(question, section):
    return get_stat_sources().find(question).sections[section][0]


def test_maximum_life_starts_with_the_plain_life_mod():
    source = first("maximum life", "items")
    assert re.fullmatch(r"\+\(10-\d+\) to maximum Life", source.lines[0])
    for item in ("Belt", "Body Armour", "Boots", "Gloves", "Helmet", "Ring"):
        assert item in source.label
    assert source.label.endswith("highest rolls only on Body Armour")
    assert "Bloodstone Amulet" in labels("maximum life", "bases")
    assert "Belly of the Beast (Explorer Armour)" in labels("maximum life", "uniques")


def test_players_words_find_the_games_words():
    for question in ("cold penetration", "cold pen", "where can I get cold penetration?"):
        assert "Damage Penetrates" in first(question, "items").lines[0]
        assert "The Pandemonius (Lapis Amulet)" in labels(question, "uniques")


def test_increased_is_no_reason_to_hide_flat_resistance():
    assert "to Cold Resistance" in first("increased cold resistance", "items").lines[0]


def test_flask_and_charm_mods_are_covered():
    assert any("Charm" in label for label in labels("increased maximum charges", "items"))
    assert any("Flask" in label for label in labels("reduced charges per use", "items"))


def test_stat_id_shows_the_line_with_that_stat():
    found = get_stat_sources().find("base_maximum_life").sections
    assert "to maximum Life" in found["items"][0].lines[0]
    assert len(found["uniques"]) > 40
    assert all("to maximum Life" in s.lines[0] for s in found["uniques"])


def test_support_gems_are_in_words():
    source = first("attack speed", "supports")
    assert re.search(r"\d+% increased Attack Speed", source.lines[0])


def test_equal_passives_are_one_entry():
    nodes = labels("cold penetration", "passive_nodes")
    assert len(nodes) == len(set(nodes))
    assert any(re.fullmatch(r"Cold Penetration \(small\) ×\d+", node) for node in nodes)


def test_closest_answer_names_the_word_it_left_out():
    found = get_stat_sources().find("crit chance with bows")
    assert found.left_out == "bows" and found.total
    assert "Nothing has all those words" in format_sources("x", found, 3)
    assert not get_stat_sources().find("zzz").total


def test_every_line_finds_its_own_source():
    """Each text the game shows, as a question without its numbers."""
    sources = get_stat_sources()._load()
    number = re.compile(r"\(?-?[\d.]+(?:--?[\d.]+\))?|[%+#]")
    answers, missing, asked = {}, [], 0
    for section, _ in SECTIONS:
        for source in sources[section][::7]:
            for line in source.lines:
                question = " ".join(number.sub(" ", line).split())
                if "_" in question or not question:
                    continue
                asked += 1
                if question not in answers:
                    answers[question] = get_stat_sources().find(question).sections
                if source.label not in {s.label for s in answers[question][section]}:
                    missing.append((section, source.label, question))
    assert asked > 900 and not missing, missing[:5]


@pytest.mark.parametrize(
    "better, worse",
    [
        ("+(10-19) to maximum Life", "Recover 2% of maximum Life on Kill"),
        ("3% increased maximum Life", "Minions have 10% increased maximum Life"),
        ("Recover 2% of maximum Life on Kill", "10% reduced maximum Life"),
        ("+10 to maximum Life", "-(15-10) to maximum Life"),
    ],
)
def test_order(better, worse):
    query = StatQuery("maximum life")
    assert query.rank(better) < query.rank(worse)


def test_all_words_must_be_in_one_line():
    assert StatQuery("fire damage").rank("+10% to Fire Resistance") is None
    assert StatQuery("").rank("anything") is None


def test_tiers_become_one_range():
    tiers = ["Adds (1-2) to (4-5) Fire Damage", "Adds (3-6) to (9-12) Fire Damage"]
    assert merge_rolls(tiers) == "Adds (1-6) to (4-12) Fire Damage"
    assert merge_rolls(["+1 to Level", "+(2-3) to Level"]) == "+(1-3) to Level"
    assert merge_rolls(["Immune to Chill"]) == "Immune to Chill"


def test_unclear_line_is_not_guessed():
    """When the text of a stat id is not among the lines, all of them are shown."""
    found = get_stat_sources().find("local_armour_and_evasion_and_energy_shield_+%").sections
    unclear = [s for s in found["uniques"] if s.lines[0].startswith("one of: ")]
    assert unclear and all("; " in s.lines[0] for s in unclear)
