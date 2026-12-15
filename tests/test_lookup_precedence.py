"""
Exact-name precedence for the inspect_* and explain_mechanic lookups.

Field bugs found answering a Reddit questions thread (2026-12-15):
  - inspect_spell_gem "Sunder" printed Elemental Sundering's header over
    Sunder's stats: v1 took the first substring hit, v2 the exact one.
  - inspect_spell_gem "Parry" returned Arcane Parry; "Cyclone" returned
    Arctic Cyclone, although exact gems exist.
  - inspect_support_gem "Splash" returned Minion Splash I with no hint that
    no "Splash" support exists.
  - explain_mechanic answered from body text: "pin" -> Projectiles,
    "totem" -> Taunt, "quality" -> Flask, "armour" -> Runic Ward.

Helper and knowledge-base tests run without MCP init. Handler tests use the
lazy fixture pattern (import inside the fixture, see PR #120).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.text_search import rank_name_matches  # noqa: E402

SKILL_GEMS = PROJECT_ROOT / "data" / "game" / "skill_gems" / "skill_gems.json"
needs_gem_data = pytest.mark.skipif(
    not SKILL_GEMS.exists(), reason="canonical skill_gems.json not present"
)


# ---------------------------------------------------------------------------
# rank_name_matches contract
# ---------------------------------------------------------------------------


def _names(ranked):
    return [item["name"] for item, _exact in ranked]


def test_exact_name_beats_earlier_substring_hit():
    items = [{"name": "Elemental Sundering"}, {"name": "Sunder"}]
    ranked = rank_name_matches("sunder", items, name_of=lambda g: g["name"])
    assert ranked[0] == ({"name": "Sunder"}, True)
    assert ranked[1] == ({"name": "Elemental Sundering"}, False)


def test_exact_id_counts_as_exact():
    items = [{"name": "Parry", "id": "ParryDagger"}, {"name": "Parry", "id": "ParrySword"}]
    ranked = rank_name_matches(
        "parrysword", items, name_of=lambda g: g["name"], ids_of=lambda g: (g["id"],)
    )
    assert ranked[0][0]["id"] == "ParrySword"
    assert ranked[0][1] is True


def test_partial_ranking_prefers_whole_word_then_shorter():
    items = [
        {"name": "Thundersplash Extravaganza"},  # mid-word hit
        {"name": "Minion Splash II"},
        {"name": "Minion Splash I"},
    ]
    ranked = rank_name_matches("splash", items, name_of=lambda g: g["name"])
    assert _names(ranked) == [
        "Minion Splash I",
        "Minion Splash II",
        "Thundersplash Extravaganza",
    ]
    assert all(exact is False for _item, exact in ranked)


def test_no_match_and_empty_query():
    items = [{"name": "Fireball"}]
    assert rank_name_matches("ice", items, name_of=lambda g: g["name"]) == []
    assert rank_name_matches("  ", items, name_of=lambda g: g["name"]) == []


# ---------------------------------------------------------------------------
# Knowledge base: find_mechanic never answers from body text
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def kb():
    from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase

    return PoE2MechanicsKnowledgeBase()


@pytest.mark.parametrize("query", ["pin", "totem", "quality"])
def test_find_mechanic_ignores_body_only_mentions(kb, query):
    assert kb.find_mechanic(query) is None


@pytest.mark.parametrize(
    "query,expected",
    [
        ("armour", "Armor"),
        ("critical strike", "Critical Strike"),
        ("chaos damage", "Chaos Damage"),
        ("ignite", "Ignite"),
    ],
)
def test_find_mechanic_resolves_names_and_aliases(kb, query, expected):
    found = kb.find_mechanic(query)
    assert found is not None and found.name == expected


def test_mentioned_in_lists_body_mentions(kb):
    assert "On Kill" in kb.mentioned_in("totem")


def test_answer_question_needs_a_real_question(kb):
    assert kb.answer_question("quality") is None


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module")
async def mcp():
    from src.mcp_server import PoE2BuildOptimizerMCP

    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    return instance


@needs_gem_data
@pytest.mark.asyncio
async def test_spell_sunder_is_sunder(mcp):
    text = (await mcp._handle_inspect_spell_gem({"spell_name": "Sunder"}))[0].text
    assert text.startswith("# Sunder\n")
    assert "SkillGemSunder" in text
    assert "Near match" not in text


@needs_gem_data
@pytest.mark.asyncio
async def test_spell_parry_lists_variants(mcp):
    text = (await mcp._handle_inspect_spell_gem({"spell_name": "Parry"}))[0].text
    assert text.startswith("# Parry\n")
    assert "share the name 'Parry'" in text
    assert "ParrySwordTwoHand" in text


@needs_gem_data
@pytest.mark.asyncio
async def test_spell_cyclone_is_not_arctic_cyclone(mcp):
    text = (await mcp._handle_inspect_spell_gem({"spell_name": "Cyclone"}))[0].text
    assert text.startswith("# Cyclone\n")


@needs_gem_data
@pytest.mark.asyncio
async def test_support_near_match_is_labelled(mcp):
    text = (await mcp._handle_inspect_support_gem({"support_name": "Splash"}))[0].text
    assert "Near match" in text
    assert "Minion Splash" in text


@pytest.mark.asyncio
async def test_explain_mechanic_totem_not_taunt(mcp):
    text = (await mcp._handle_explain_mechanic({"mechanic_name": "totem"}))[0].text
    assert "# Taunt" not in text
    assert "mention it: On Kill" in text


@pytest.mark.asyncio
async def test_explain_mechanic_armour_alias(mcp):
    text = (await mcp._handle_explain_mechanic({"mechanic_name": "armour"}))[0].text
    assert "\nARMOR\n" in text
    assert "RUNIC WARD" not in text
