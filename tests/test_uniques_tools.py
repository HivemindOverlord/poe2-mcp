"""
Tests for the unique-item data provider + MCP tools (list_all_uniques /
inspect_unique).

Data model (1.0, 2026-12-12 -- game files primary):
  * Roster, stash category, internal id, flavour text: game .datc64 tables.
  * Every mod line: rendered from 1.0 mods.datc64 values via the game's own
    stat_descriptions.csd. The unique->mod-id membership is server-side (not
    in the client), so it comes from PoB2 Export mod-id lists and is flagged
    per record ('mod_membership_source'). PoB rendered text is reconciliation
    only (_meta.pob_reconciliation), never merged.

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


# ---------------------------------------------------------------------------
# Game-file provenance (1.0 rebuild)
# ---------------------------------------------------------------------------


def _meta() -> dict:
    import json

    return json.loads(UNIQUES_JSON.read_text(encoding="utf-8"))["_meta"]


def test_mod_text_is_game_rendered(provider):
    u = provider.get_unique_by_name("Runeseeker's Call")
    assert u["mod_text_source"] == "game_files"
    assert u["mod_membership_source"] == "pob2_export_mod_ids"
    assert "UniqueLocalIncreasedRuneEffect1" in u["mod_ids"]
    # Granted skill name resolved via modgrantedskills -> skillgems (game data).
    assert u["mods"][0] == "Grants Skill: The Stars Answer"


def test_range_rendering_uses_game_rolls(provider):
    # Ab Aeterno current roll range comes straight from the 1.0 mod row.
    u = provider.get_unique_by_name("Ab Aeterno")
    assert "(200-250)% increased Armour, Evasion and Energy Shield" in u["mods"]
    # Legacy-variant lines are filtered, no {variant:} markup leaks through.
    assert not any(m.startswith("{") for m in u["mods"])


def test_game_only_unique_present_with_flavour(provider):
    # New 1.0 unique: in the game roster, flavour text from flavourtext.datc64,
    # no membership list and no game row pinned on it -> honest empty mods.
    u = provider.get_unique_by_name("The Leviathan")
    assert u is not None and u["confirmed_in_game_data"]
    assert u["internal_id"].startswith("FourUnique")
    assert "scales" in (u["flavour_text"] or "")
    assert u["mods"] == [] and u["mod_membership_source"] is None


def test_pob_reconciliation_is_report_only():
    meta = _meta()
    rec = meta["pob_reconciliation"]
    assert rec["uniques_compared"] > 300
    assert rec["line_match_pct"] > 90.0
    assert meta["mod_text_source"] == "game_files"
    assert "no client-side" in meta["unique_mod_link_investigation"]["verdict"]


def test_fmt_range_formats():
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
    from extract_uniques_data import _current_set, _fmt_range

    d = lambda v: {"v": v, "fmt": "d"}  # noqa: E731
    assert _fmt_range(d(10), d(20), "") == "(10-20)"
    assert _fmt_range(d(60), d(40), "") == "(40-60)"  # negate flips order
    assert _fmt_range(d(-12), d(-6), "") == "-(12-6)"
    assert _fmt_range(d(-30), d(30), "+") == "+(-30-30)"
    assert _fmt_range(d(5), d(5), "+") == "+5"
    assert _current_set(["Pre 0.4.0", "Pre 0.5.0", "Current"]) == {3}
    assert _current_set(["Fire (Pre 0.2.1 )", "Fire"]) == {2}
    assert _current_set(["Helmet", "Boots"]) == {1, 2}


@pytest.mark.asyncio
async def test_inspect_unique_provenance_is_canonical(handlers):
    M, shim = handlers
    text = (await M._handle_inspect_unique(shim, {"name": "The Leviathan"}))[0].text
    assert "canonical" in text.lower()
    assert "PoB2 oracle" not in text
    assert "Hand-authored" not in text
    assert "server-side" in text  # honest no-mod-text explanation
    # game-row membership is labelled partial, with the unpinned live lines listed
    text = (await M._handle_inspect_unique(shim, {"name": "Kaom's Roots"}))[0].text
    assert "mod membership: game_unique_mod_rows" in text
    assert "Partial list" in text and "mod row not pinned: Cannot be Light Stunned" in text
