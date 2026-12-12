"""
Tests for the unique-item data provider + MCP tools (list_all_uniques /
inspect_unique).

Data model (commander-ratified 2026-07-17):
  * Roster + mod text come from the PoB2 community clone (oracle).
  * In-game existence is flagged per record via 'confirmed_in_game_data',
    cross-checked against uniquestashlayout.datc64 -> words.datc64.

These tests lock:
  1. The canonical uniques.json exists and loads through FreshDataProvider.
  2. Punctuation-insensitive name lookup works (Runeseeker's Call).
  3. Records carry the expected shape (base/slot/mods/rarity).
  4. The MCP handlers format list + inspect output and return did-you-mean
     suggestions on a near-miss.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data.fresh_data_provider import GAME_DATA_PATH, FreshDataProvider  # noqa: E402

UNIQUES_JSON = GAME_DATA_PATH / "uniques" / "uniques.json"


@pytest.fixture(scope="module")
def provider():
    FreshDataProvider._instance = None
    FreshDataProvider._initialized = False
    return FreshDataProvider()


# ---------------------------------------------------------------------------
# Data preconditions
# ---------------------------------------------------------------------------


def test_uniques_file_exists():
    assert UNIQUES_JSON.exists(), (
        f"Canonical uniques file missing: {UNIQUES_JSON}. "
        "Run: python scripts/extract_uniques_data.py"
    )


def test_provider_loads_uniques(provider):
    uniques = provider.get_all_uniques()
    assert len(uniques) > 300, f"Expected the full PoE2 unique roster, got {len(uniques)}"


def test_stats_summary_includes_uniques(provider):
    assert provider.get_stats_summary().get("uniques") == len(provider.get_all_uniques())


# ---------------------------------------------------------------------------
# Lookup: Runeseeker's Call (the item that kicked this off)
# ---------------------------------------------------------------------------


def test_runeseekers_call_lookup_exact(provider):
    u = provider.get_unique_by_name("Runeseeker's Call")
    assert u is not None
    assert u["base"] == "Runic Fork"
    assert u["slot"] == "wand"


def test_runeseekers_call_punctuation_insensitive(provider):
    """No apostrophe, lowercase — should still resolve."""
    u = provider.get_unique_by_name("runeseekers call")
    assert u is not None and u["name"] == "Runeseeker's Call"


def test_unique_record_shape(provider):
    u = provider.get_unique_by_name("Runeseeker's Call")
    for key in ("name", "base", "slot", "mods", "rarity", "confirmed_in_game_data"):
        assert key in u, f"unique record missing '{key}'"
    assert isinstance(u["mods"], list) and u["mods"]
    assert u["rarity"]["drop_tier"] in {"boss", "league", "vendor", "general", "unknown"}


def test_missing_unique_returns_none(provider):
    assert provider.get_unique_by_name("Definitely Not A Real Unique 9000") is None


# ---------------------------------------------------------------------------
# MCP handlers (called unbound with a minimal shim)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def handlers():
    from src.mcp_server import PoE2BuildOptimizerMCP

    class Shim:
        _UNIQUE_TIER_RANK = PoE2BuildOptimizerMCP._UNIQUE_TIER_RANK

    return PoE2BuildOptimizerMCP, Shim()


@pytest.mark.asyncio
async def test_inspect_unique_handler(handlers):
    M, shim = handlers
    out = await M._handle_inspect_unique(shim, {"name": "runeseekers call"})
    text = out[0].text
    assert "Runeseeker's Call" in text
    assert "Runic Fork" in text
    # 1.0 halved this (0.5: 200%) -- pin the 1.0 value.
    assert "100% increased effect of Socketed Runes" in text


@pytest.mark.asyncio
async def test_inspect_unique_did_you_mean(handlers):
    M, shim = handlers
    out = await M._handle_inspect_unique(shim, {"name": "runeseker cal"})
    text = out[0].text
    assert "Not Found" in text
    assert "Runeseeker's Call" in text  # suggested


@pytest.mark.asyncio
async def test_list_all_uniques_filters(handlers):
    M, shim = handlers
    out = await M._handle_list_all_uniques(shim, {"slot": "wand", "limit": 500})
    text = out[0].text
    assert "Runeseeker's Call" in text
    # Slot filter should not leak a helmet unique into a wand listing
    assert "Grand Cuisses" not in text


@pytest.mark.asyncio
async def test_list_all_uniques_rarity_sort(handlers):
    M, shim = handlers
    out = await M._handle_list_all_uniques(
        shim, {"drop_tier": "boss", "sort_by": "rarity", "limit": 500}
    )
    text = out[0].text
    # Every listed line in a boss-tier filter must be tagged boss
    assert "(boss" in text
    assert "matches" in text
