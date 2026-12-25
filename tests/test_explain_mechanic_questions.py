"""explain_mechanic answers full questions, not just bare terms.

"how does armour work" used to match nothing and return a ranking of
unrelated stats.
"""

import asyncio

import pytest

from src.data.keyword_definitions import get_keyword_definitions
from src.knowledge.poe2_mechanics import PoE2MechanicsKnowledgeBase
from src.knowledge.question_topics import find_topics, is_question
from src.mcp_server import PoE2BuildOptimizerMCP


@pytest.fixture(scope="module")
def is_known():
    keywords, kb = get_keyword_definitions(), PoE2MechanicsKnowledgeBase()
    return lambda term: bool(keywords.find(term) or kb.get_mechanic(term))


@pytest.fixture(scope="module")
def server():
    s = PoE2BuildOptimizerMCP()
    s.mechanics_kb = PoE2MechanicsKnowledgeBase()
    return s


def _ask(server, query):
    return asyncio.run(server._handle_explain_mechanic({"mechanic_name": query}))[0].text


@pytest.mark.parametrize(
    "question,topics",
    [
        ("how does armour work", ["armour"]),
        ("How does armour work?", ["armour"]),
        ("explain energy shield", ["energy shield"]),
        ("how does stun threshold work", ["stun threshold"]),
        ("how does chaos inoculation work", ["chaos inoculation"]),
        ("what's the difference between freeze and chill", ["freeze", "chill"]),
        ("what is a mark", ["mark"]),
        ("armour vs evasion?", ["armour", "evasion"]),
    ],
)
def test_finds_the_terms_a_question_is_about(is_known, question, topics):
    assert find_topics(question, is_known) == topics


@pytest.mark.parametrize(
    "query",
    ["how does it work", "how does xyzzy work", "what is the best build", "how much more"],
)
def test_question_without_a_game_term_finds_nothing(is_known, query):
    assert find_topics(query, is_known) == []


@pytest.mark.parametrize(
    "query", ["armour", "ignite proliferation", "support_ignite_proliferation_radius", "island", ""]
)
def test_plain_searches_are_not_questions(query):
    assert not is_question(query)


def test_question_gets_the_same_entry_as_the_bare_term(server):
    answer = _ask(server, "how does armour work")
    assert "Game terms found in your question: armour" in answer
    assert answer.endswith(_ask(server, "armour"))


def test_comparison_defines_both_terms(server):
    answer = _ask(server, "what's the difference between freeze and chill")
    assert "In-game definition: Freeze" in answer
    assert "In-game definition: Chill" in answer


def test_unknown_question_still_falls_through(server):
    assert "found in your question" not in _ask(server, "how does xyzzy work")
