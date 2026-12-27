"""What tripped up AI models that used the tools for the first time.

Three of them answered players' questions seeing only what a chat client sees. Each test here
is a wrong turn one of them took, or a reply it had to guess about.
"""

import asyncio

import pytest

from src.calculator.v2_spell_db import trigger_note
from src.gem_wording import skill_lines, support_lines
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.build_ranker import assumptions
from src.optimizer.gear_upgrade import reject_reason


@pytest.fixture(scope="module")
def ask():
    loop = asyncio.new_event_loop()
    server = PoE2BuildOptimizerMCP()
    loop.run_until_complete(server.initialize())

    def _ask(tool, **options):
        return loop.run_until_complete(server.handle_call_tool(tool, options))[0].text

    yield _ask
    loop.run_until_complete(server.cleanup())
    loop.close()


# ---- "a passive near the Witch start" ------------------------------------


def test_tree_can_be_asked_from_a_class_start(ask):
    text = ask("analyze_passive_tree", start_class="witch", target_notable="Vile Mending")
    assert "from the Witch start" in text
    assert "points" in text and "**Vile Mending Stats:**" in text
    assert "## Nearest Notables" in text
    assert "is not a class" in ask("analyze_passive_tree", start_class="Templar")
    assert "`start_class`" in ask("analyze_passive_tree")


def test_an_ascendancy_or_its_nodes_alone_still_start_somewhere(ask):
    by_name = ask(
        "analyze_passive_tree", ascendancy="Titan", target_notable="Titan's Determination"
    )
    assert "**Distance:**" in by_name
    only_ascendancy_nodes = ask(
        "analyze_passive_tree", ascendancy="Lich", node_ids=[39470], target_notable="Vile Mending"
    )
    assert "cannot be reached" not in only_ascendancy_nodes
    unknown = ask("analyze_passive_tree", node_ids=[1], target_notable="Vile Mending")
    assert "Pass `start_class`" in unknown


def test_a_class_name_is_not_answered_with_another_node(ask):
    assert ask("inspect_passive_node", node_name="Witch").startswith("# Witch starting point")
    assert "**Near match**" in ask("inspect_passive_node", node_name="Witchb")
    assert "**Near match**" not in ask("inspect_passive_node", node_name="Witchbane")


# ---- items ---------------------------------------------------------------


def test_base_items_can_be_chosen_from_the_list(ask):
    text = ask("list_all_base_items", filter_type="Two Hand Mace", max_level=35)
    first = next(line for line in text.splitlines() if line.startswith("- "))
    assert "Leaden Greathammer" in first and "level 33" in first and "DPS" in first
    assert "Crumbling Maul" not in text  # level 38


def test_mods_that_only_the_genesis_tree_gives_say_so(ask):
    assert "Genesis Tree" in ask("get_mod_tiers", mod_base="GlobalIncreaseSpellSkillGemLevel")
    assert "Genesis Tree" not in ask("get_mod_tiers", mod_base="fire resistance", item_type="Ring")
    lines = ask("find_stat_sources", query="level of all spell skills").splitlines()
    ring = [line for line in lines if "Ring" in line and "all Spell Skills" in line]
    amulet = [line for line in lines if "Amulet" in line and "all Spell Skills — suffix" in line]
    assert ring and all("Genesis Tree" in line for line in ring)
    assert amulet and "Genesis Tree" not in amulet[0]


def test_stat_question_may_name_the_item(ask):
    text = ask("find_stat_sources", query="fire resistance on a ring")
    assert "Nothing has all those words" not in text
    rows = [line for line in text.splitlines() if line.startswith("- ")]
    assert rows and all("Ring" in row for row in rows)
    # Not an item: the words are searched as before
    assert "Only mods that roll on" not in ask("find_stat_sources", query="damage on full life")


def test_sceptres_count_as_spirit_sources(ask):
    text = ask("find_stat_sources", query="spirit", limit=100)
    assert "Rattling Sceptre" in text and "100 Spirit" in text
    defiler = next(line for line in text.splitlines() if "The Dark Defiler" in line)
    assert "100 Spirit (from its base)" in defiler
    power = next(line for line in text.splitlines() if "Font of Power" in line)
    assert "increased Spirit (its base has 100 Spirit)" in power


# ---- gems ----------------------------------------------------------------


def test_spark_is_the_players_spark(ask):
    text = ask("calculate_character_dps", spell_name="Spark", gem_level=20)
    assert "SparkPlayer" in text and "Earthbound" not in text
    assert "is triggered, not cast" not in text


def test_shortened_and_tierless_support_names(ask):
    assert "- Concentrated Area" in ask("inspect_support_gem", support_name="conc effect")
    text = ask(
        "validate_support_combination",
        support_gems=["Heft", "Brutality"],
        active_skill="Boneshatter",
    )
    assert text.startswith("Valid combination") and "checked as Brutality I" in text


def test_chaining_is_a_tag(ask):
    assert "**Arc**" in ask("list_all_spells", filter_tags=["chaining"])


def test_gem_effects_are_in_the_games_words(ask):
    text = ask("inspect_support_gem", support_name="Concentrated Area")
    assert "- Supported Skills deal 30% more Area Damage" in text
    assert "- Supported Skills have 50% less Area of Effect" in text
    lines, left = support_lines({"support_ice_bite_base_buff_duration": 6000, "no_such_stat": 1})
    assert lines == ["Ice Bite duration is 6 seconds"] and left == {"no_such_stat": 1}
    own, _ = skill_lines({"number_of_chains": 2})
    assert not any("Supported" in line for line in own)


# ---- mechanics -----------------------------------------------------------


def test_summaries_agree_with_the_game_text(ask):
    stun = ask("explain_mechanic", mechanic_name="stun")
    assert "CANNOT BE HEAVY STUNNED" not in stun and "stun avoidance" not in stun
    assert "raised Shield" in stun
    shield = ask("explain_mechanic", mechanic_name="energy shield")
    assert "Immune to POISON" not in shield
    assert "Poison deals no damage to you" in shield


def test_nearest_notables_for_one_stat_in_one_call(ask):
    text = ask("analyze_passive_tree", start_class="Shadow", filter_stat="poison")
    listed = text.split("## Nearest notables with 'poison'")[1].split("### ")[1:]
    assert 3 <= len(listed) <= 12
    assert all("oison" in entry for entry in listed)
    points = [int(entry.split("(")[1].split(" ")[0]) for entry in listed]
    assert points == sorted(points)
    # The same distance as asking for that notable by name
    name = listed[0].split(" (")[0]
    path = ask("analyze_passive_tree", start_class="Shadow", target_notable=name)
    assert f"**Distance:** {points[0]} points" in path


def test_a_question_about_a_path_is_not_buried(ask):
    text = ask("analyze_passive_tree", node_ids=[44683], target_notable="Low Tolerance")
    assert "## Small Nodes" not in text and "- **Allocated:**" in text
    steps = [line for line in text.splitlines() if line[:1].isdigit()]
    assert f"**Distance:** {len(steps)} nodes" in text
    assert "## Small Nodes" in ask("analyze_passive_tree", node_ids=[44683])


# ---- the player's build in Path of Building ------------------------------


def test_a_main_skill_that_only_triggers_is_flagged():
    toad = trigger_note("Bursting Fen Toad")
    assert "is triggered, not used by you" in toad
    assert trigger_note("Spark") == "" and trigger_note("Poisonburst Arrow") == ""
    assert trigger_note(None) == "" and trigger_note("Bursting") == ""


def test_every_missing_attribute_is_named():
    base = {"CombinedDPS": 100, "TotalEHP": 100, "Str": 50, "Dex": 50, "Int": 50}
    needs = {"ReqStr": 60, "ReqDex": 50, "ReqInt": 70}
    assert reject_reason({**base, **needs}, base) == "Str, Int requirements unmet"


def test_ranking_states_the_gem_level_it_used():
    assert "Gem level 20" in assumptions(20)[0]
    assert "gem level 18" in assumptions(18)[0]
