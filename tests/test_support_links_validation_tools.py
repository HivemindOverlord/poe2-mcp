"""Support gem tools: skills with minions, and gems that grant several skills.

The expected answers were read from Path of Building 1.0 (commit 76a451c47,
CalcTools.lua canGrantedEffectSupportActiveSkill).
"""

import asyncio

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.support_search import support_pool
from src.optimizer.support_validation import (
    describe_type_expression,
    load_rule_data,
    validate_support_rules,
)

WORKS = [
    # The gem's second skill takes the support.
    ("Wind Dancer", "Maim"),
    ("Wind Dancer", "Magnified Area II"),
    ("Dark Effigy", "Controlled Destruction"),
    ("Fortifying Cry", "Heavy Swing"),
    ("Slicing Winds", "Defy II"),
    ("Explosive Transmutation", "Bursting Plague"),
    # The skill's minions take it.
    ("Wild Protector", "Rapid Attacks II"),
    ("Skeletal Cleric", "Rapid Casting II"),
    ("Ravenous Swarm", "Culling Strike II"),
    ("Supporting Fire", "Brutality II"),
    ("Companion: Plague Harvester", "Rage III"),
]
# These were "unverified" before the minion types were extracted.
FAILS = [
    ("Soul Offering", "Rapid Attacks II"),
    ("Tame Beast", "Maim"),
    ("Skeletal Cleric", "Maim"),
    ("Wind Dancer", "Spell Cascade"),
    ("Dagger Stab", "Multitrap"),
]


def _call(handler, **arguments):
    async def run():
        server = PoE2BuildOptimizerMCP()
        try:
            return (await getattr(server, f"_handle_{handler}")(arguments))[0].text
        finally:
            await server.cleanup()

    return asyncio.run(run())


@pytest.mark.parametrize("skill,support", WORKS)
def test_support_that_works_is_accepted_without_a_warning(skill, support):
    result = validate_support_rules([support], [skill])
    assert result["valid"], result["reason"]
    assert not result["warnings"]


@pytest.mark.parametrize("skill,support", FAILS)
def test_support_that_does_nothing_is_rejected(skill, support):
    result = validate_support_rules([support], [skill])
    assert not result["valid"]
    assert not result["unverified"]


def test_support_that_ignores_minions_is_rejected_for_a_minion_match():
    rules = load_rule_data()
    minions_only = []
    for record in rules._unique_supports():
        if record.get("ignore_minion_types") and record.get("require_skill_types") == ["Attack"]:
            minions_only.append(record["gem_name"])
    assert minions_only
    for name in minions_only:
        assert not validate_support_rules([name], ["Wild Protector"])["valid"], name


def test_support_can_fit_the_skill_another_support_grants():
    assert not validate_support_rules(["Withering Touch"], ["Elemental Weakness"])["valid"]
    rules = load_rule_data()
    granting = [
        record["gem_name"]
        for record in rules._unique_supports()
        if any("Hit" in e.skill_types for e in rules.granted_with(record["id"], ""))
    ]
    assert any(
        validate_support_rules(["Withering Touch", name], ["Elemental Weakness"])["valid"]
        for name in granting
    )


def test_shared_name_means_the_plain_gem():
    rules = load_rule_data()
    for name, effect in (("Spark", "SparkPlayer"), ("Lightning Bolt", "LightningBoltPlayer")):
        assert [e.effect_id for e in rules.find_active(name)] == [effect]
    unique = rules.find_active("UniqueEarthboundTriggeredSparkPlayer")
    assert [e.effect_id for e in unique] == ["UniqueEarthboundTriggeredSparkPlayer"]


def test_support_search_offers_supports_for_the_second_skill():
    pool, known = support_pool(load_rule_data(), "Wind Dancer")
    assert known
    assert {"Maim", "Magnified Area II"} <= {support.name for support in pool}


def test_validate_tool_names_the_skill_that_takes_the_support():
    text = _call("validate_support_combination", support_gems=["Maim"], active_skill="Wind Dancer")
    assert text.startswith("Valid combination")
    extra = text.split("Active skill Gale Force")[1]
    assert "Granted by: Wind Dancer" in extra
    assert "Supported by: Maim" in extra


def test_inspect_support_states_the_rule_and_the_family():
    text = _call("inspect_support_gem", support_name="Maim")
    assert "skills with Attack and Hit, or whose minions have them" in text
    assert "**Gem Family**: Maim" in text
    echo = _call("inspect_support_gem", support_name="Spell Echo")
    assert "minions" not in echo.split("**Compatible With**")[1].split("\n")[0]
    assert "**Never Works With**:" in echo


def test_inspect_finds_a_companion_by_its_monster_name():
    text = _call("inspect_spell_gem", spell_name="Companion: Plague Harvester")
    assert "SkillGemSummonBeast" in text


@pytest.mark.parametrize(
    "expression,words",
    [
        (["Attack"], "Attack"),
        (["Attack", "Warcry", "OR", "Hit", "AND"], "(Attack or Warcry) and Hit"),
        (["Channel", "HasSeals", "Totem", "NOT", "AND"], "Channel or (HasSeals and not Totem)"),
    ],
)
def test_type_rule_in_words(expression, words):
    assert describe_type_expression(expression) == words
