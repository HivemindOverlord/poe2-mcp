"""
Tests for ``search_items`` on canonical 1.0 game data.

Background: ``search_items`` used to query data/poe2_datc64.db, a pre-0.5
SQLite mirror with no builder script, so it served stale items (no 1.0 shield
classes, no new uniques). It now reads data/game/base_items + data/game/uniques
through FreshDataProvider via src/data/item_search.py.

Hermetic: data/game/*.json is git-tracked; no network, no DB, no PoB.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.fresh_data_provider import FreshDataProvider  # noqa: E402
from src.data.item_search import (  # noqa: E402
    current_unique_mods,
    format_search_results,
    search_items,
)


@pytest.fixture(scope="module")
def data():
    FreshDataProvider._instance = None
    FreshDataProvider._initialized = False
    p = FreshDataProvider()
    return p.get_all_base_items(), p.get_all_uniques()


# ---------------------------------------------------------------------------
# Pure-function behaviour (synthetic data)
# ---------------------------------------------------------------------------

_BASES = {
    "A/Targe1": {
        "name": "Hardwood Targe",
        "item_class": "Targe",
        "item_class_name": "Targes",
        "drop_level": 1,
    },
    "A/Tower1": {
        "name": "Splintered Tower Shield",
        "item_class": "TowerShield",
        "item_class_name": "Tower Shields",
        "drop_level": 1,
    },
    "A/Dnt": {"name": "[DNT-UNUSED] Targe", "item_class": "Targe", "drop_level": 1},
    "A/Gem1": {"name": "Spear Stab", "item_class": "Active Skill Gem", "drop_level": 1},
    "A/Gem2": {"name": "Spear Stab", "item_class": "Active Skill Gem", "drop_level": 0},
}
_UNIQUES = [
    {
        "name": "Arvil's Wheel",
        "base": "Hardwood Targe",
        "slot": "shield",
        "variants": ["Pre 0.1.1", "Current"],
        "mods": ["{variant:1}Old line", "{variant:2}New line", "{tags:life}+50 to maximum Life"],
    }
]


def test_punctuation_insensitive_unique_lookup():
    res = search_items("arvils wheel", {}, _BASES, _UNIQUES)
    assert res[0]["kind"] == "unique"
    assert res[0]["name"] == "Arvil's Wheel"
    assert res[0]["item_class"] == "Targe"  # resolved via its base


def test_exact_name_ranks_first():
    res = search_items("hardwood targe", {}, _BASES, _UNIQUES)
    assert res[0]["name"] == "Hardwood Targe"
    # The unique on that base still matches (via base name), but ranks lower.
    assert any(r["name"] == "Arvil's Wheel" for r in res)


def test_item_class_filter_is_exact_and_plural_tolerant():
    for cls in ("Targe", "targes", "TARGE"):
        names = {r["name"] for r in search_items("e", {"item_class": cls}, _BASES, _UNIQUES)}
        assert "Hardwood Targe" in names
        assert "Splintered Tower Shield" not in names
    towers = search_items("shield", {"item_class": "Tower Shield"}, _BASES, _UNIQUES)
    assert [r["name"] for r in towers] == ["Splintered Tower Shield"]
    # "Shield" alone must not match the 1.0 split classes.
    assert search_items("shield", {"item_class": "Shield"}, _BASES, _UNIQUES) == []


def test_rarity_filter_selects_kind():
    uniq = search_items("targe", {"rarity": "unique"}, _BASES, _UNIQUES)
    assert uniq and all(r["kind"] == "unique" for r in uniq)
    norm = search_items("targe", {"rarity": "normal"}, _BASES, _UNIQUES)
    assert norm and all(r["kind"] == "base" for r in norm)


def test_dnt_rows_and_duplicates_dropped():
    names = [r["name"] for r in search_items("targe", {}, _BASES, _UNIQUES)]
    assert not any(n.startswith("[DNT") for n in names)
    stabs = search_items("spear stab", {}, _BASES, _UNIQUES)
    assert len(stabs) == 1 and stabs[0]["drop_level"] == 1  # droppable copy kept


def test_current_variant_mods_only():
    assert current_unique_mods(_UNIQUES[0]) == ["New line", "+50 to maximum Life"]


@pytest.mark.parametrize(
    "query,filters",
    [("", {}), ("   ", {}), ("x" * 101, {}), ("!!!", {}), ("targe", {"rarity": "bogus"})],
)
def test_invalid_input_raises_value_error(query, filters):
    with pytest.raises(ValueError):
        search_items(query, filters, _BASES, _UNIQUES)


def test_format_empty_results():
    assert format_search_results("nope", []) == "No items found matching 'nope'"


# ---------------------------------------------------------------------------
# Real 1.0 data (git-tracked data/game/)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cls", ["Targe", "TowerShield", "Crest Shield"])
def test_new_1_0_shield_classes_searchable(data, cls):
    bases, uniques = data
    res = search_items("shield" if cls != "Targe" else "targe", {"item_class": cls}, bases, uniques)
    assert len(res) >= 10, f"Expected 1.0 {cls} bases, got {len(res)}"
    assert all(
        r["item_class"].lower().replace(" ", "") == cls.lower().replace(" ", "") for r in res
    )


def test_targe_query_finds_targe_bases(data):
    bases, uniques = data
    res = search_items("Targe", {}, bases, uniques)
    names = {r["name"] for r in res}
    assert "Hardwood Targe" in names
    assert any(r["kind"] == "base" and r["item_class"] == "Targe" for r in res)
    # Targe uniques are reachable through their base too.
    assert "Arvil's Wheel" in names


def test_1_0_unique_findable(data):
    """Eyes of the Runefather (Venerable Defender, a 1.0 Targe base)."""
    bases, uniques = data
    res = search_items("eyes of the runefather", {}, bases, uniques)
    top = res[0]
    assert top["kind"] == "unique"
    assert top["name"] == "Eyes of the Runefather"
    assert top["item_class"] == "Targe"
    assert top["mods"], "current-variant mod text should be present"


@pytest.mark.asyncio
async def test_handler_returns_canonical_results():
    from src.mcp_server import PoE2BuildOptimizerMCP

    out = await PoE2BuildOptimizerMCP._handle_search_items(
        None, {"query": "Arvil's Wheel", "filters": {"rarity": "unique"}}
    )
    text = out[0].text
    assert "Arvil's Wheel" in text
    assert "Unique Hardwood Targe" in text
    assert "data/game/base_items" in text


@pytest.mark.asyncio
async def test_handler_invalid_input_is_graceful():
    from src.mcp_server import PoE2BuildOptimizerMCP

    out = await PoE2BuildOptimizerMCP._handle_search_items(
        None, {"query": "targe", "filters": {"rarity": "bogus"}}
    )
    assert out[0].text.startswith("Invalid search:")
    out = await PoE2BuildOptimizerMCP._handle_search_items(None, {})
    assert out[0].text.startswith("Invalid search:")
