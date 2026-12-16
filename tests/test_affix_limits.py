"""
Tests for rarity-dependent prefix/suffix limits.

Hermetic: the limits module, ModDataProvider.validate_mod_combination and the
validate_item_mods / get_available_mods handlers all run against synthetic mod
data. One drift test re-reads the real rarity.datc64 and is skipped when the
gitignored extraction is absent.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.affix_limits import (
    RARITY_AFFIX_LIMITS,
    check_affix_counts,
    get_affix_limits,
    read_rarity_table,
)

SYNTHETIC_MODS = [
    {"mod_id": "IncreasedLife1", "generation_type_name": "PREFIX", "level_requirement": 1},
    {"mod_id": "IncreasedMana1", "generation_type_name": "PREFIX", "level_requirement": 1},
    {"mod_id": "AddedPhysical1", "generation_type_name": "PREFIX", "level_requirement": 1},
    {"mod_id": "AddedFire1", "generation_type_name": "PREFIX", "level_requirement": 1},
    {"mod_id": "FireResist1", "generation_type_name": "SUFFIX", "level_requirement": 1},
    {"mod_id": "ColdResist1", "generation_type_name": "SUFFIX", "level_requirement": 1},
]

# ---------------------------------------------------------------------------
# Limits module
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rarity, prefixes, suffixes",
    [("magic", 1, 1), ("rare", 3, 3), ("normal", 0, 0), ("  Magic ", 1, 1)],
)
def test_limits_per_rarity(rarity, prefixes, suffixes):
    limits = get_affix_limits(rarity)
    assert (limits.max_prefixes, limits.max_suffixes) == (prefixes, suffixes)


def test_default_rarity_is_rare():
    assert get_affix_limits(None) == RARITY_AFFIX_LIMITS["rare"]
    assert get_affix_limits("") == RARITY_AFFIX_LIMITS["rare"]


@pytest.mark.parametrize("rarity", ["unique", "legendary"])
def test_unsupported_rarity_raises(rarity):
    with pytest.raises(ValueError):
        get_affix_limits(rarity)


def test_magic_two_prefixes_flagged():
    errors = check_affix_counts(2, 0, get_affix_limits("magic"))
    assert len(errors) == 1 and "prefixes" in errors[0] and "Magic" in errors[0]


def test_rare_three_and_three_ok():
    assert check_affix_counts(3, 3, get_affix_limits("rare")) == []


def test_normal_any_affix_flagged():
    assert check_affix_counts(0, 1, get_affix_limits("normal"))


RARITY_TABLE = PROJECT_ROOT / "data" / "extracted" / "Data" / "balance" / "rarity.datc64"


@pytest.mark.skipif(not RARITY_TABLE.exists(), reason="extracted rarity.datc64 not present")
def test_constants_match_game_table():
    table = read_rarity_table(RARITY_TABLE)
    for rarity, limits in RARITY_AFFIX_LIMITS.items():
        assert table[rarity] == limits


# ---------------------------------------------------------------------------
# ModDataProvider.validate_mod_combination
# ---------------------------------------------------------------------------


@pytest.fixture
def provider():
    from src.data.mod_data_provider import ModDataProvider

    # Bypass the singleton/file load; validation only needs the id index.
    inst = object.__new__(ModDataProvider)
    inst._mods_by_id = {m["mod_id"]: m for m in SYNTHETIC_MODS}
    return inst


def test_provider_magic_two_prefixes_invalid(provider):
    result = provider.validate_mod_combination(["IncreasedLife1", "IncreasedMana1"], rarity="magic")
    assert not result["valid"]
    assert any("prefixes" in e for e in result["errors"])


def test_provider_default_rare_unchanged(provider):
    result = provider.validate_mod_combination(
        ["IncreasedLife1", "IncreasedMana1", "AddedPhysical1", "FireResist1"]
    )
    assert result["valid"], result["errors"]


def test_provider_rare_four_prefixes_invalid(provider):
    result = provider.validate_mod_combination(
        ["IncreasedLife1", "IncreasedMana1", "AddedPhysical1", "AddedFire1"]
    )
    assert not result["valid"]


def test_provider_unique_rejected(provider):
    result = provider.validate_mod_combination(["IncreasedLife1"], rarity="unique")
    assert not result["valid"]
    assert "Unique" in result["errors"][0]


# ---------------------------------------------------------------------------
# MCP handlers (synthetic DATA_DIR)
# ---------------------------------------------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    import src.mcp_server as mcp_server

    (tmp_path / "poe2_mods_extracted.json").write_text(
        json.dumps({"mods": SYNTHETIC_MODS}), encoding="utf-8"
    )
    monkeypatch.setattr(mcp_server, "DATA_DIR", tmp_path)
    # Handlers under test touch no instance state; skip the heavy __init__.
    return object.__new__(mcp_server.PoE2BuildOptimizerMCP)


@pytest.mark.asyncio
async def test_handler_magic_two_prefixes_invalid(server):
    r = await server._handle_validate_item_mods(
        {"mod_ids": ["IncreasedLife1", "IncreasedMana1"], "rarity": "magic"}
    )
    text = r[0].text
    assert "**Valid:** NO" in text
    assert "Prefixes: 2/1" in text
    assert "Too many prefixes for a Magic item" in text


@pytest.mark.asyncio
async def test_handler_magic_one_and_one_valid(server):
    r = await server._handle_validate_item_mods(
        {"mod_ids": ["IncreasedLife1", "FireResist1"], "rarity": "magic"}
    )
    assert "**Valid:** YES" in r[0].text


@pytest.mark.asyncio
async def test_handler_default_rare(server):
    r = await server._handle_validate_item_mods(
        {"mod_ids": ["IncreasedLife1", "IncreasedMana1", "FireResist1", "ColdResist1"]}
    )
    text = r[0].text
    assert "**Valid:** YES" in text
    assert "**Rarity:** Rare" in text
    assert "Prefixes: 2/3" in text


@pytest.mark.asyncio
async def test_handler_unique_rejected(server):
    r = await server._handle_validate_item_mods({"mod_ids": ["IncreasedLife1"], "rarity": "unique"})
    assert r[0].text.startswith("Error:")


@pytest.mark.asyncio
async def test_available_mods_reports_magic_budget(server):
    r = await server._handle_get_available_mods({"generation_type": "PREFIX", "rarity": "magic"})
    assert "**Magic items allow:** 1 prefixes" in r[0].text


@pytest.mark.asyncio
async def test_available_mods_normal_has_no_slots(server):
    r = await server._handle_get_available_mods({"generation_type": "SUFFIX", "rarity": "normal"})
    assert "Normal items take no explicit suffix mods" in r[0].text


@pytest.mark.asyncio
async def test_available_mods_without_rarity_unchanged(server):
    r = await server._handle_get_available_mods({"generation_type": "PREFIX"})
    assert "items allow" not in r[0].text
