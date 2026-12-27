"""
Where uniques come from: the MCP tools and the web list of uniques.

Both said that a unique is restricted to the league that added it. In 80 real builds of the 1.0
league, 37 different uniques from Dawn of the Hunt were worn. "Vendor" held only items that can no
longer be obtained, and 76 uniques were in no tab of the page.
"""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from src.data.unique_sources import SOURCE_TIERS, drop_tier, source_text
from src.mcp_server import PoE2BuildOptimizerMCP

ROOT = Path(__file__).parent.parent
PAGE = (ROOT / "web/static/uniques.html").read_text(encoding="utf-8")
UNIQUES = json.loads((ROOT / "web/static/data/uniques.json").read_text(encoding="utf-8"))["uniques"]


async def ask(tool, **arguments):
    return (await PoE2BuildOptimizerMCP().handle_call_tool(tool, arguments))[0].text


@pytest.mark.parametrize(
    "source, league, tier",
    [
        ("Drops from unique{Zarokh, the Temporal}", None, "boss"),
        ("Drops from unique{Atziri's Vault} in normal{Vaal Temple}", "Fate of the Vaal", "boss"),
        ("No longer obtainable", "Dawn of the Hunt", "unobtainable"),
        (None, "Dawn of the Hunt", "general"),
        (None, None, "general"),
    ],
)
def test_tier_from_pob_fields(source, league, tier):
    unique = {"source": source, "league": league, "mod_membership_source": "pob2_export_mod_ids"}
    assert drop_tier(unique) == tier
    assert "{" not in source_text(unique)


def test_a_unique_missing_from_pob_has_an_unknown_source():
    assert drop_tier({"source": None, "mod_membership_source": None}) == "unknown"


def test_page_has_a_tab_for_every_unique():
    tabs = set(re.findall(r'\{ key: "(\w+)"', PAGE)) - {"all"}
    assert tabs == set(SOURCE_TIERS)
    assert Counter(u["rarity"]["drop_tier"] for u in UNIQUES) == Counter(map(drop_tier, UNIQUES))
    assert not [u["name"] for u in UNIQUES if "{" in (u["source"] or "")]


@pytest.mark.asyncio
async def test_tools_do_not_call_a_league_a_restriction():
    listed = await ask("list_all_uniques", name="Sunsplinter")
    assert "(general, added in Dawn of the Hunt)" in listed
    detail = await ask("inspect_unique", unique_name="Sunsplinter")
    assert "**Added in:** Dawn of the Hunt" in detail and "no special source" in detail


@pytest.mark.asyncio
async def test_boss_and_unobtainable():
    assert "Drops from Arbiter of Ash in The Burning Monolith" in await ask(
        "inspect_unique", unique_name="Ab Aeterno"
    )
    assert "Blessed Bonds" in await ask("list_all_uniques", drop_tier="unobtainable")


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["league", "vendor", "rare"])
async def test_an_old_or_wrong_tier_gets_an_explanation(tier):
    reply = await ask("list_all_uniques", drop_tier=tier)
    assert "unobtainable" in reply and "0 matches" not in reply
