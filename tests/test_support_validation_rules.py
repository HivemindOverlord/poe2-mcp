"""
Tests for game-data support validation (validate_support_combination).

Three layers:
  * Synthetic records exercise the rule engine itself (type expressions, gem
    families, add_skill_types fixpoint, minion-type uncertainty, name folding).
  * The canonical 1.0 data checks the known-bad cases from the 2026-12-15
    build sweep and the main-group support lists of the 80 swept builds
    (tests/fixtures/sweep_support_groups_v1.json holds gem NAMES only).
  * The MCP handlers check wiring: active_skill argument, cited data fields,
    and list_all_supports sort_by=damage_multiplier.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.optimizer.support_validation import (  # noqa: E402
    FIELD_GEM_FAMILY,
    FIELD_REQUIRE,
    SupportRuleData,
    eval_type_expression,
    fold_name,
    load_rule_data,
    support_damage_multiplier,
    validate_support_rules,
)

FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "sweep_support_groups_v1.json"
CANONICAL_SUPPORTS = PROJECT_ROOT / "data" / "game" / "support_gems" / "support_gems.json"


# ---------------------------------------------------------------------------
# Synthetic records (shape of support_gems.json / skill_gems.json / v2)
# ---------------------------------------------------------------------------


def _support(sid, name, family, require=(), exclude=(), add=()):
    return {
        "id": sid,
        "name": f"{name} Support",
        "gem_name": name,
        "gem_family": list(family),
        "require_skill_types": list(require),
        "exclude_skill_types": list(exclude),
        "add_skill_types": list(add),
    }


@pytest.fixture(scope="module")
def synthetic():
    supports = {
        "SupWideA": _support("SupWideA", "Wide Area I", ["Widen"], ["Area"]),
        "SupWideB": _support("SupWideB", "Wide Area II", ["Widen"], ["Area"]),
        "SupFocus": _support("SupFocus", "Focus Area", ["Focus"], ["Area"]),
        "SupSpellHit": _support(
            "SupSpellHit", "Spell Strike", ["SpellStrike"], ["Hit", "Spell", "AND"]
        ),
        "SupNotTrig": _support("SupNotTrig", "Untriggered", ["Untrig"], ["Hit"], ["Triggered"]),
        "SupMakeArea": _support("SupMakeArea", "Area Maker", ["Maker"], ["Spell"], add=["Area"]),
        "SupMelee": _support("SupMelee", "Melee Boost", ["MeleeBoost"], ["Melee"]),
        "SupAccent": _support("SupAccent", "Oisín's Pledge", ["Pledge"], ["Hit"]),
    }
    skill_gems = [
        {
            "name": "Test Bolt",
            "gem_type": "Spell",
            "variant_id": "TestBolt",
            "granted_effect": {"effect_id": "TestBoltPlayer", "skill_types": ["Spell", "Hit"]},
        },
        {
            "name": "Test Slam",
            "gem_type": "Attack",
            "variant_id": "TestSlam",
            "granted_effect": {
                "effect_id": "TestSlamPlayer",
                "skill_types": ["Attack", "Hit", "Melee", "Area"],
            },
        },
    ]
    skills_v2 = {
        "TestTriggeredPlayer": {
            "name": "Test Trigger",
            "skillTypes": ["Spell", "Hit", "Triggered", "Area"],
        },
        "TestPetPlayer": {"name": "Summon Test Pet", "skillTypes": ["Minion", "CreatesMinion"]},
        # Monster skill sharing a player skill's display name.
        "TestBoltMonsterArea": {"name": "Test Bolt", "skillTypes": ["Spell", "Hit", "Area"]},
    }
    return SupportRuleData.from_records(supports, skill_gems, skills_v2)


def test_fold_name_handles_diacritics_suffix_and_case():
    assert fold_name("Oisín's Oath Support") == "oisin's oath"
    assert fold_name("oisin's_oath") == "oisin's oath"
    assert fold_name("  Magnified  Area II ") == "magnified area ii"


@pytest.mark.parametrize(
    "expression,types,expected",
    [
        (["Hit"], {"Hit"}, True),
        (["Hit", "Spell", "AND"], {"Hit"}, False),
        (["Hit", "Spell", "AND"], {"Hit", "Spell"}, True),
        (["Hit", "Spell", "OR"], {"Spell"}, True),
        (["Triggered", "NOT"], {"Spell"}, True),
        (["Triggered", "NOT"], {"Triggered"}, False),
        # No operator: any leftover true value matches (PoB doesTypeExpressionMatch).
        (["Area", "MinionsCanExplode"], {"MinionsCanExplode"}, True),
        (["Area", "MinionsCanExplode"], {"Spell"}, False),
    ],
)
def test_eval_type_expression(expression, types, expected):
    assert eval_type_expression(expression, types) is expected


def test_eval_type_expression_unknown_minion_types_is_none():
    assert eval_type_expression(["Attack"], {"Minion"}, minion_types_unknown=True) is None
    # A definite false operand still decides an AND.
    assert eval_type_expression(["Attack", "NOT"], {"Attack"}, minion_types_unknown=True) is False
    assert eval_type_expression(["Minion", "Attack", "OR"], {"Minion"}, True) is True


def test_same_family_conflicts_and_cites_field(synthetic):
    result = validate_support_rules(["Wide Area I", "Wide Area II"], data=synthetic)
    assert result["valid"] is False
    assert result["conflicts"] == [("Wide Area I", "Wide Area II")]
    assert result["conflict_details"][0]["gem_family"] == ["Widen"]
    assert FIELD_GEM_FAMILY in result["reason"]


def test_different_families_do_not_conflict(synthetic):
    result = validate_support_rules(["Wide Area I", "Focus Area"], data=synthetic)
    assert result["valid"] is True
    assert result["conflicts"] == []


def test_duplicate_support_is_rejected(synthetic):
    result = validate_support_rules(["Focus Area", "Focus Area Support"], data=synthetic)
    assert result["valid"] is False


def test_unknown_support_is_an_error_with_suggestions(synthetic):
    result = validate_support_rules(["Wide Area"], data=synthetic)
    assert result["valid"] is False
    assert result["unknown_supports"][0]["suggestions"][:2] == ["Wide Area I", "Wide Area II"]


def test_active_skill_given_as_support_is_an_error(synthetic):
    result = validate_support_rules(["Test Bolt"], data=synthetic)
    assert result["valid"] is False
    assert "active skill, not a support" in result["reason"]


def test_require_expression_against_skill(synthetic):
    ok = validate_support_rules(["Spell Strike"], ["Test Bolt"], data=synthetic)
    assert ok["valid"] is True
    bad = validate_support_rules(["Spell Strike"], ["Test Slam"], data=synthetic)
    assert bad["valid"] is False
    assert bad["incompatible"][0]["require_skill_types"] == ["Hit", "Spell", "AND"]
    assert FIELD_REQUIRE in bad["incompatible"][0]["fields"]


def test_exclude_expression_against_skill(synthetic):
    result = validate_support_rules(["Untriggered"], ["Test Trigger"], data=synthetic)
    assert result["valid"] is False
    assert "exclude_skill_types" in result["reason"]


def test_add_skill_types_unlock_other_supports(synthetic):
    # Focus Area needs Area; Test Bolt gains Area only from Area Maker, and
    # the order of the supports must not matter (PoB re-checks rejected ones).
    for order in (["Focus Area", "Area Maker"], ["Area Maker", "Focus Area"]):
        result = validate_support_rules(order, ["Test Bolt"], data=synthetic)
        assert result["valid"] is True, result["reason"]
        assert "Area" in result["active_skills"][0]["skill_types_with_supports"]
    alone = validate_support_rules(["Focus Area"], ["Test Bolt"], data=synthetic)
    assert alone["valid"] is False


def test_support_valid_if_it_applies_to_any_skill_in_group(synthetic):
    result = validate_support_rules(
        ["Melee Boost", "Spell Strike"], ["Test Bolt", "Test Slam"], data=synthetic
    )
    assert result["valid"] is True, result["reason"]


def test_minion_skill_requirement_is_unverified_not_invalid(synthetic):
    result = validate_support_rules(["Melee Boost"], ["Summon Test Pet"], data=synthetic)
    assert result["valid"] is True
    assert result["unverified"][0]["support"] == "Melee Boost"
    assert "minions" in result["warnings"][0]["message"]


def test_monster_variant_of_player_skill_is_ignored(synthetic):
    # "Test Bolt" also names a monster effect with Area; only the player
    # effect (id containing "Player") counts.
    assert [e.effect_id for e in synthetic.find_active("Test Bolt")] == ["TestBoltPlayer"]
    result = validate_support_rules(["Focus Area"], ["Test Bolt"], data=synthetic)
    assert result["valid"] is False
    assert FIELD_REQUIRE in result["incompatible"][0]["fields"]


def test_unknown_active_skill_is_an_error(synthetic):
    result = validate_support_rules(["Focus Area"], ["Nope Skill"], data=synthetic)
    assert result["valid"] is False
    assert result["unknown_skills"] == ["Nope Skill"]


def test_diacritic_support_name_resolves(synthetic):
    result = validate_support_rules(["Oisin's Pledge"], data=synthetic)
    assert result["valid"] is True
    assert result["resolved"] == {"Oisin's Pledge": "SupAccent"}


def test_support_damage_multiplier():
    multiplier, used = support_damage_multiplier(
        {
            "support_a_damage_+%_final": 30,
            "support_b_damage_+%_final": -50,
            "support_x_stun_damage_+%_final": 500,
            "support_y_damage_+%_final_per_stack": 8,
            "unrelated_stat": 99,
            "flag_damage_+%_final": True,
        }
    )
    assert multiplier == pytest.approx(1.3 * 0.5)
    assert set(used) == {"support_a_damage_+%_final", "support_b_damage_+%_final"}
    assert support_damage_multiplier({}) == (1.0, {})


# ---------------------------------------------------------------------------
# Canonical 1.0 game data
# ---------------------------------------------------------------------------

needs_canonical = pytest.mark.skipif(
    not CANONICAL_SUPPORTS.exists(), reason="canonical support_gems.json not present"
)


@needs_canonical
@pytest.mark.parametrize(
    "supports,skills,fragment",
    [
        (["Spell Cascade"], ["Guillotine"], "require_skill_types ['Cascadable']"),
        (["Minion Mastery"], ["Arc"], "require_skill_types ['Minion']"),
        (["Not A Real Gem"], None, "Unknown support gem 'Not A Real Gem'"),
        (["Magnified Area I", "Magnified Area II"], None, "IncreasedAreaOfEffect"),
        (["Projectile Acceleration", "Heavy Projectiles II"], None, "ProjectileSpeed"),
        (["Spell Echo"], ["Not A Real Skill"], "Unknown active skill"),
        # Player Arc has no Area type; the skeleton-mage minion's Arc in
        # skill_gems_v2.json does, and must not make Concentrated Area valid.
        (["Concentrated Area"], ["Arc"], "require_skill_types ['Area', 'MinionsCanExplode']"),
    ],
)
def test_known_bad_cases_fail_with_reason(supports, skills, fragment):
    result = validate_support_rules(supports, skills)
    assert result["valid"] is False
    assert fragment in result["reason"]


@needs_canonical
@pytest.mark.parametrize(
    "supports,skills",
    [
        (["Concentrated Area", "Magnified Area II"], None),
        (["Concentrated Area", "Magnified Area II"], ["Flameblast"]),
        (["Swift Affliction I"], ["Flameblast"]),
        (["Brutality I"], ["Dagger Stab"]),
        (["Oisin's Oath"], ["Arc"]),
        (["Oisín's Oath"], None),
    ],
)
def test_known_good_cases_pass_without_warnings(supports, skills):
    result = validate_support_rules(supports, skills)
    assert result["valid"] is True, result["reason"]
    assert result["warnings"] == []


def _sweep_groups():
    with open(FIXTURE, "r", encoding="utf-8") as handle:
        return json.load(handle)["groups"]


@needs_canonical
def test_sweep_fixture_holds_names_only():
    groups = _sweep_groups()
    assert len(groups) >= 70
    for group in groups:
        assert set(group) == {"active_skills", "supports"}
        assert all(isinstance(n, str) for n in group["active_skills"] + group["supports"])


@needs_canonical
@pytest.mark.parametrize("index", range(80))
def test_every_swept_main_group_is_valid(index):
    groups = _sweep_groups()
    if index >= len(groups):
        pytest.skip("fewer distinct groups than builds")
    group = groups[index]
    result = validate_support_rules(group["supports"], group["active_skills"])
    assert result["valid"] is True, f"{group}: {result['reason']}"
    assert result["conflicts"] == []
    # Only the minion-type data gap may produce warnings.
    for warning in result["warnings"]:
        assert "minions' skill types" in warning["message"]


@needs_canonical
def test_sweep_supports_alone_have_no_family_conflicts():
    data = load_rule_data()
    for group in _sweep_groups():
        result = validate_support_rules(group["supports"], None, data)
        assert result["valid"] is True, result["reason"]


# ---------------------------------------------------------------------------
# MCP handlers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def mcp_server():
    from src.mcp_server import PoE2BuildOptimizerMCP

    return PoE2BuildOptimizerMCP()


@needs_canonical
@pytest.mark.asyncio
async def test_handler_rejects_spell_cascade_on_guillotine(mcp_server):
    result = await mcp_server._handle_validate_support_combination(
        {"support_gems": ["Spell Cascade"], "active_skill": "Guillotine"}
    )
    text = result[0].text
    assert text.startswith("Invalid combination")
    assert "Cascadable" in text
    assert "**Tier**: computed" in text


@needs_canonical
@pytest.mark.asyncio
async def test_handler_accepts_group_and_lists_skill_types(mcp_server):
    result = await mcp_server._handle_validate_support_combination(
        {
            "support_gems": ["Concentrated Area", "Magnified Area II"],
            "active_skills": ["Flameblast"],
        }
    )
    text = result[0].text
    assert text.startswith("Valid combination")
    assert "FlameblastPlayer" in text
    assert "gem_family" in text


@needs_canonical
@pytest.mark.asyncio
async def test_handler_legacy_spell_name_alias(mcp_server):
    result = await mcp_server._handle_validate_support_combination(
        {"support_gems": ["Minion Mastery"], "spell_name": "Arc"}
    )
    assert result[0].text.startswith("Invalid combination")


@needs_canonical
@pytest.mark.asyncio
async def test_list_all_supports_sorts_by_damage_multiplier(mcp_server):
    result = await mcp_server._handle_list_all_supports(
        {"sort_by": "damage_multiplier", "limit": 25, "format": "compact"}
    )
    payload = json.loads(result[0].text)
    multipliers = [row["damage_multiplier"] for row in payload["results"]]
    assert multipliers == sorted(multipliers, reverse=True)
    assert multipliers[0] > 1.0
    by_name = await mcp_server._handle_list_all_supports(
        {"sort_by": "name", "limit": 25, "format": "compact"}
    )
    assert json.loads(by_name[0].text)["results"] != payload["results"]


def test_optimizer_family_check_without_gem_family_on_record():
    """Supports loaded from SQLite carry no gem_family; the optimizer must
    still reject a shared family by looking the gem up in support_gems.json."""
    if not CANONICAL_SUPPORTS.exists():
        pytest.skip("canonical support_gems.json not present")
    from src.optimizer.gem_synergy_calculator import GemSynergyCalculator, SupportGemEffect

    calc = object.__new__(GemSynergyCalculator)
    mag_one = SupportGemEffect(name="Magnified Area I")
    mag_two = SupportGemEffect(name="Magnified Area II")
    conc = SupportGemEffect(name="Concentrated Area")
    assert calc._is_valid_combination([("a", mag_one), ("b", mag_two)]) is False
    assert calc._is_valid_combination([("a", conc), ("b", mag_two)]) is True
    assert calc._is_valid_combination([("a", mag_one), ("a_alias", mag_one)]) is False
