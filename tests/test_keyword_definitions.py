"""
In-game keyword definitions (keywordpopups.datc64 -> data/game/keywords/
keywords.json) and their use as Tier 0 in explain_mechanic.

The popups are GGG's own text for bracketed game terms. They settle values
the hand-authored knowledge base got wrong (dual wield bonus, Runic Ward,
chill/shock durations), so explain_mechanic shows them first.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.keyword_definitions import KeywordDefinitions  # noqa: E402

KEYWORDS = PROJECT_ROOT / "data" / "game" / "keywords" / "keywords.json"
needs_data = pytest.mark.skipif(not KEYWORDS.exists(), reason="keywords.json not present")


@pytest.fixture(scope="module")
def kw():
    return KeywordDefinitions()


# ---------------------------------------------------------------------------
# Lookup contract (synthetic data)
# ---------------------------------------------------------------------------


def _write(tmp_path: Path, rows: list) -> Path:
    path = tmp_path / "keywords.json"
    path.write_text(json.dumps({"keywords": rows}), encoding="utf-8")
    return path


def test_id_and_term_match_ignoring_case_and_spacing(tmp_path):
    k = KeywordDefinitions(
        _write(
            tmp_path, [{"id": "DualWield", "term": "Dual Wielding", "definition": "x", "links": []}]
        )
    )
    for q in ("DualWield", "dual wield", "Dual Wielding", "dual-wielding"):
        assert k.find(q)["id"] == "DualWield", q


def test_plural_and_alias(tmp_path):
    k = KeywordDefinitions(
        _write(
            tmp_path,
            [
                {"id": "Sword", "term": "Swords", "definition": "x", "links": []},
                {"id": "Armour", "term": "Armour", "definition": "y", "links": []},
            ],
        )
    )
    assert k.find("sword")["id"] == "Sword"
    assert k.find("armor")["id"] == "Armour"


def test_id_beats_another_rows_term(tmp_path):
    k = KeywordDefinitions(
        _write(
            tmp_path,
            [
                {"id": "Other", "term": "Ignite", "definition": "wrong", "links": []},
                {"id": "Ignite", "term": "Ignite", "definition": "right", "links": []},
            ],
        )
    )
    assert k.find("ignite")["definition"] == "right"


def test_missing_file_is_empty(tmp_path):
    k = KeywordDefinitions(tmp_path / "nope.json")
    assert k.available is False
    assert k.find("ignite") is None


# ---------------------------------------------------------------------------
# Real 1.0 data
# ---------------------------------------------------------------------------


@needs_data
@pytest.mark.parametrize(
    "query,phrase",
    [
        ("ward", "last line of protection"),
        ("dual wield", "does not confer any passive benefits"),
        ("chill", "8 seconds on non-players"),
        ("flammability", "1% chance to Ignite the target for every 5%"),
        ("bleed", "Physical damage over time"),
        ("wither", "Damage Over Time Taken"),
        ("fortify", "doubles your Stun Threshold"),
        ("cull", "35% or below"),
        ("cooldown", "Cooldown Recovery Rate"),
        ("frenzy charges", "do not grant any inherent benefits"),
        ("endurance charge", "15 seconds"),
    ],
)
def test_real_definitions(kw, query, phrase):
    entry = kw.find(query)
    assert entry is not None
    assert phrase in entry["definition"]
    assert "[" not in entry["definition"]  # link markup stripped


@needs_data
def test_extractor_reproduces_committed_file():
    """The committed JSON matches a fresh extraction (when the table exists)."""
    source = PROJECT_ROOT / "data" / "extracted" / "data" / "balance" / "keywordpopups.datc64"
    if not source.exists():
        pytest.skip("keywordpopups.datc64 not extracted")
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from extract_keyword_popups_v1 import extract

    fresh = extract(source)["keywords"]
    committed = json.loads(KEYWORDS.read_text(encoding="utf-8"))["keywords"]
    assert fresh == committed


# ---------------------------------------------------------------------------
# explain_mechanic Tier 0
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module")
async def mcp():
    from src.mcp_server import PoE2BuildOptimizerMCP

    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    return instance


@needs_data
@pytest.mark.asyncio
async def test_definition_shown_before_hand_authored_summary(mcp):
    text = (await mcp._handle_explain_mechanic({"mechanic_name": "ignite"}))[0].text
    assert text.startswith("## In-game definition: Ignite")
    assert text.index("In-game definition") < text.index("Hand-authored summary")


@needs_data
@pytest.mark.asyncio
async def test_term_without_entry_gets_definition(mcp):
    text = (await mcp._handle_explain_mechanic({"mechanic_name": "totem"}))[0].text
    assert text.startswith("## In-game definition: Totems")
    assert "# Taunt" not in text
