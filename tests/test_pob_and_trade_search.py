"""Trade search, against a stand-in for the trade site that answers in its format."""

import json

import httpx
import pytest

from src.api import trade_api
from src.api.trade_api import TradeAPI, TradeError, find_mod_ids, parse_listing
from src.mcp_server import PoE2BuildOptimizerMCP

STATS = [
    {
        "id": "pseudo",
        "entries": [
            {"id": "pseudo.life", "text": "+# total maximum Life"},
            {"id": "pseudo.fire", "text": "+#% total to Fire Resistance"},
        ],
    },
    {
        "id": "explicit",
        "entries": [
            {"id": "explicit.life", "text": "# to maximum Life"},
            {"id": "explicit.speed_local", "text": "#% increased [Attack|Attack] Speed (Local)"},
            {"id": "explicit.speed", "text": "#% increased Attack Speed"},
            {"id": "explicit.bow", "text": "#% increased Attack Speed with Bows"},
            {"id": "explicit.spell", "text": "# to Level of all Spell Skills"},
        ],
    },
]
CATEGORIES = [
    (None, "Any"),
    ("armour.helmet", "Helmet"),
    ("armour.chest", "Body Armour"),
    ("accessory.ring", "Ring"),
    ("flask.charm", "Charm"),
    ("jewel", "Any Jewel"),
]
LISTS = {
    "leagues": [{"id": "Current League"}, {"id": "Standard"}],
    "stats": STATS,
    "filters": [
        {
            "filters": [
                {
                    "id": "category",
                    "option": {"options": [{"id": i, "text": t} for i, t in CATEGORIES]},
                }
            ]
        }
    ],
}
LISTING = {
    "listing": {
        "price": {"amount": 5, "currency": "exalted"},
        "account": {"name": "Seller#1234"},
    },
    "item": {
        "name": "Demon Crown",
        "typeLine": "Imperial Greathelm",
        "ilvl": 81,
        "corrupted": True,
        "properties": [
            {"name": "Helmet", "values": []},
            {"name": "[Armour|Armour]", "values": [["695", 1]]},
            {"name": "Consumes {0} of {1} Charges", "values": [["15", 0], ["40", 0]]},
        ],
        "runeMods": [{"description": "+18% to [Resistances|Fire Resistance]"}],
        "explicitMods": [{"description": "+134 to maximum Life\nand more"}],
    },
}


class Site:
    """Answers like the trade site and keeps what was asked."""

    def __init__(self):
        self.queries, self.paths = [], []
        self.search_reply = httpx.Response(200, json={"id": "Q1", "total": 1, "result": ["a"]})

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/trade2")
        self.paths.append(path)
        assert "Mozilla" not in request.headers["User-Agent"]
        if path.startswith("/data/"):
            return httpx.Response(200, json={"result": LISTS[path.split("/")[-1]]})
        if path.startswith("/search/"):
            self.queries.append(json.loads(request.content)["query"])
            return self.search_reply
        return httpx.Response(200, json={"result": [LISTING, None]})


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def search(site):
    server = PoE2BuildOptimizerMCP()
    server.trade_api = TradeAPI(transport=httpx.MockTransport(site))

    async def call(**args):
        return (await server.handle_call_tool("search_trade_items", args))[0].text

    return call


@pytest.mark.asyncio
async def test_slot_mods_and_price_reach_the_site(search, site):
    text = await search(slots=["helmet"], mods={"maximum life": 80}, max_price=20)
    query = site.queries[0]
    assert query["filters"]["type_filters"]["filters"]["category"] == {"option": "armour.helmet"}
    assert query["filters"]["trade_filters"]["filters"]["price"] == {"max": 20}
    assert query["stats"] == [
        {"type": "and", "filters": [{"id": "pseudo.life", "value": {"min": 80}}]}
    ]
    assert "/search/poe2/Current League" in site.paths
    assert "**5 exalted**: Demon Crown Imperial Greathelm (item level 81, corrupted)" in text
    assert "/trade2/search/poe2/Current%20League/Q1" in text


@pytest.mark.asyncio
async def test_every_slot_is_searched(search, site):
    await search(slots=["chest", "rings", "charm", "jewel"])
    asked = [q["filters"]["type_filters"]["filters"]["category"]["option"] for q in site.queries]
    assert asked == ["armour.chest", "accessory.ring", "flask.charm", "jewel"]


@pytest.mark.asyncio
async def test_unique_by_name_and_price_in_one_currency(search, site):
    await search(item_name="Demon Crown", max_price=2, currency="divine", league="standard")
    assert site.queries[0]["name"] == "Demon Crown"
    price = site.queries[0]["filters"]["trade_filters"]["filters"]["price"]
    assert price == {"max": 2, "option": "divine"}
    assert "/search/poe2/Standard" in site.paths


@pytest.mark.asyncio
async def test_local_and_global_form_of_a_mod_both_count(search, site):
    await search(mods={"increased attack speed": 10})
    group = site.queries[0]["stats"][1]
    assert group["type"] == "count" and group["value"] == {"min": 1}
    assert {f["id"] for f in group["filters"]} == {"explicit.speed", "explicit.speed_local"}


def test_mod_names():
    assert find_mod_ids("+#% to Fire Resistance", STATS) == ["pseudo.fire"]
    assert find_mod_ids("level of all spell skills", STATS) == ["explicit.spell"]
    with pytest.raises(TradeError, match="fits 3 mods"):
        find_mod_ids("attack speed", STATS)
    with pytest.raises(TradeError, match="no mod like"):
        find_mod_ids("banana", STATS)
    with pytest.raises(TradeError):
        find_mod_ids("+#%", STATS)


def test_listing_is_readable_and_leaves_out_the_seller():
    item = parse_listing(LISTING)
    assert item["properties"] == ["Armour 695", "Consumes 15 of 40 Charges"]
    assert item["mods"] == ["+18% to Fire Resistance (rune)", "+134 to maximum Life and more"]
    assert "Seller" not in str(item)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args, answer",
    [
        ({}, "give slots, mods or item_name"),
        ({"slots": ["hat"]}, "No item category 'hat'"),
        ({"slots": ["ring"], "league": "Abyss"}, "Leagues: Current League, Standard"),
        ({"slots": ["ring"], "mods": {"maximum life": "x"}}, "lowest value"),
        ({"slots": ["ring"], "currency": "gold"}, "currency"),
        ({"slots": ["ring"], "max_price": -1}, "max_price"),
        ({"slots": ["ring"] * 5}, "slots"),
        ({"slots": [""]}, "slots"),
    ],
)
async def test_wrong_input_gets_a_clear_answer(search, site, args, answer):
    assert answer in await search(**args)
    assert not site.queries


@pytest.mark.asyncio
async def test_a_failed_search_does_not_read_as_nothing_for_sale(search, site):
    site.search_reply = httpx.Response(400, json={"error": {"message": "Unknown item name"}})
    text = await search(item_name="Nope")
    assert "Unknown item name" in text and "Nothing for sale" not in text
    site.search_reply = httpx.Response(200, json={"id": "Q", "total": 0, "result": []})
    assert "Nothing for sale" in await search(item_name="Nope")
    site.search_reply = httpx.Response(503, text="<html>")
    assert "HTTP 503" in await search(item_name="Nope")
    site.search_reply = httpx.Response(403, text="<html>")
    assert "blocks this client" in await search(item_name="Nope")


@pytest.mark.asyncio
async def test_limits_of_the_site_are_kept(search, site, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(trade_api.asyncio, "sleep", sleep)
    headers = {
        "X-Rate-Limit-Rules": "Ip",
        "X-Rate-Limit-Ip": "5:10:60,15:60:300",
        "X-Rate-Limit-Ip-State": "4:10:0,4:60:0",
    }
    body = {"id": "Q", "total": 0, "result": []}
    site.search_reply = httpx.Response(200, json=body, headers=headers)
    await search(slots=["ring"])
    assert not waits
    await search(slots=["ring"])
    # The time since the first search counts towards the 10 s; a slow machine needs some of it.
    assert len(waits) == 1 and 0 < waits[0] <= 10

    site.search_reply = httpx.Response(429, json={}, headers={"Retry-After": "300"})
    assert "300 s" in await search(slots=["ring"])
    asked = len(site.queries)
    assert "request limit" in await search(slots=["ring"])
    assert len(site.queries) == asked  # not asked again while blocked
