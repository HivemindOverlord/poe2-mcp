"""
Search the official trade site for items.

The site answers without a login. A session cookie (POESESSID) is optional; the site then allows
more filters in one search.

Data flow: slot, mod and league names in words -> ids from the site's own lists (/data/...)
-> one search per slot -> the cheapest listings -> plain dicts.
"""

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

try:
    from ..config import settings
except ImportError:
    from src.config import settings

logger = logging.getLogger(__name__)

SITE = "https://www.pathofexile.com"
# The site refuses clients that do not say what they are. Never pose as a browser here.
CLIENT_NAME = "trade-search-client/1.0"
MAX_WAIT_SECONDS = 15.0  # longer waits are reported instead
MAX_LISTINGS = 10  # the site gives details for ten items at a time

# "exalted_equivalent" also finds items priced in another currency of the same worth.
CURRENCIES = ("exalted_equivalent", "exalted", "divine", "chaos", "regal", "annul", "mirror")

SLOT_ALIASES = {
    "chest": "body armour",
    "body": "body armour",
    "helm": "helmet",
    "neck": "amulet",
    "shield": "any shield",
    "jewel": "any jewel",
    "flask": "any flask",
}
MOD_GROUPS = ("enchant", "rune", "implicit", "fractured", "explicit", "desecrated", "crafted")


class TradeError(Exception):
    """A search that could not be done; the message is for the player."""


def plain_text(text: str) -> str:
    """The site's markup as one line: "[Resistances|Fire Resistance]" -> "Fire Resistance"."""
    return " ".join(re.sub(r"\[(?:[^|\]]*\|)?([^\]]*)\]", r"\1", text).split())


def _mod_words(text: str) -> frozenset:
    """The words that tell mods apart: "+#% total to Fire Resistance" -> {fire, resistance}."""
    words = re.findall(r"[a-z']+", plain_text(text).lower().replace("(local)", ""))
    return frozenset(word for word in words if word not in ("to", "total", "of", "the"))


def find_mod_ids(name: str, groups: List[Dict[str, Any]]) -> List[str]:
    """The site's ids for a mod in words. Two when a mod has a local and a global form.

    Totals over all mods of an item ("pseudo") win over the single mod.
    """
    wanted = _mod_words(name)
    entries = [
        entry
        for group_id in ("pseudo", "explicit")
        for group in groups
        if group["id"] == group_id
        for entry in group["entries"]
    ]
    if not wanted:
        raise TradeError(f"'{name}' does not name a mod.")
    exact = [entry for entry in entries if _mod_words(entry["text"]) == wanted]
    if exact:
        pseudo = [entry for entry in exact if entry["id"].startswith("pseudo.")]
        return [entry["id"] for entry in pseudo[:1] or exact]
    close = [entry for entry in entries if wanted <= _mod_words(entry["text"])]
    texts = sorted({plain_text(entry["text"]) for entry in close}, key=len)
    if len(texts) == 1:
        return [entry["id"] for entry in close]
    if texts:
        shown = "; ".join(texts[:8])
        raise TradeError(f"'{name}' fits {len(texts)} mods. Use the full text of one: {shown}")
    raise TradeError(f"The trade site has no mod like '{name}'.")


class TradeAPI:
    """Client for the trade site of Path of Exile 2."""

    def __init__(
        self,
        poesessid: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.client = httpx.AsyncClient(
            base_url=f"{SITE}/api/trade2",
            timeout=30.0,
            headers={"User-Agent": CLIENT_NAME},
            transport=transport,
        )
        cookie = poesessid or settings.POESESSID
        if cookie:
            self.client.cookies.set("POESESSID", cookie, domain="www.pathofexile.com")
        self._lists: Dict[str, List[Dict[str, Any]]] = {}
        self._free_at: Dict[str, float] = {}  # kind of request -> when the next one may go out
        self._lock = asyncio.Lock()  # one request at a time, so the limits are counted right

    async def close(self) -> None:
        await self.client.aclose()

    async def _request(self, kind: str, method: str, path: str, **options: Any) -> Dict[str, Any]:
        """One request within the site's limits. Raises TradeError with the reason."""
        async with self._lock:
            wait = self._free_at.get(kind, 0.0) - time.monotonic()
            if wait > MAX_WAIT_SECONDS:
                raise TradeError(f"The trade site's request limit is used up for {wait:.0f} s.")
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                response = await self.client.request(method, path, **options)
            except httpx.HTTPError as error:
                raise TradeError(f"The trade site did not answer ({type(error).__name__}).")
            self._free_at[kind] = time.monotonic() + _pause_after(response)

        if response.status_code == 429:
            raise TradeError(
                f"The trade site's request limit is used up for {_pause_after(response):.0f} s."
            )
        if response.status_code == 403:
            raise TradeError("The trade site blocks this client or connection (HTTP 403).")
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.is_success and isinstance(body, dict):
            return body
        reason = ((body.get("error") or {}) if isinstance(body, dict) else {}).get("message")
        raise TradeError(
            f"The trade site refused the request: {reason or f'HTTP {response.status_code}'}"
        )

    async def _list(self, name: str) -> List[Dict[str, Any]]:
        """One of the site's own lists (leagues, filters, stats), read once."""
        if name not in self._lists:
            self._lists[name] = (await self._request("data", "GET", f"/data/{name}"))["result"]
        return self._lists[name]

    async def find_league(self, name: Optional[str]) -> str:
        """The site's league name. Without a name: the current league."""
        leagues = [entry["id"] for entry in await self._list("leagues")]
        if not name:
            return leagues[0]
        for league in leagues:
            if league.lower() == name.strip().lower():
                return league
        raise TradeError(f"No league '{name}' on the trade site. Leagues: {', '.join(leagues)}.")

    async def find_category(self, slot: str) -> str:
        """The site's item category for a slot or item class in words."""
        options = {
            option["text"].lower(): option["id"]
            for group in await self._list("filters")
            for entry in group["filters"]
            if entry["id"] == "category"
            for option in entry["option"]["options"]
            if option["id"]
        }
        wanted = slot.strip().lower()
        wanted = SLOT_ALIASES.get(wanted, wanted)
        for name in (wanted, wanted.rstrip("s"), f"any {wanted}"):
            if name in options:
                return options[name]
        raise TradeError(f"No item category '{slot}'. Categories: {', '.join(options)}.")

    async def mod_filters(self, mods: Dict[str, float]) -> List[Dict[str, Any]]:
        """The filter groups for mods in words with their lowest value."""
        required, groups = [], []
        for name, lowest in mods.items():
            ids = find_mod_ids(name, await self._list("stats"))
            filters = [{"id": mod_id, "value": {"min": lowest}} for mod_id in ids]
            if len(filters) == 1:
                required += filters
            else:
                groups.append({"type": "count", "value": {"min": 1}, "filters": filters})
        return [{"type": "and", "filters": required}, *groups]

    async def search(
        self,
        league: str,
        slot: Optional[str] = None,
        mods: Optional[Dict[str, float]] = None,
        item_name: Optional[str] = None,
        max_price: Optional[float] = None,
        currency: str = CURRENCIES[0],
        limit: int = 5,
    ) -> Dict[str, Any]:
        """The cheapest items for sale now that have all the mods.

        Returns {"total", "url", "items"}. ``league`` comes from find_league.
        """
        query: Dict[str, Any] = {
            "status": {"option": "securable"},  # instant buyout
            "stats": await self.mod_filters(mods or {}),
            "filters": {},
        }
        if item_name:
            query["name"] = item_name
        if slot:
            category = {"option": await self.find_category(slot)}
            query["filters"]["type_filters"] = {"filters": {"category": category}}
        if max_price is not None:
            price: Dict[str, Any] = {"max": max_price}
            if currency != CURRENCIES[0]:
                price["option"] = currency
            query["filters"]["trade_filters"] = {"filters": {"price": price}}

        found = await self._request(
            "search",
            "POST",
            f"/search/poe2/{quote(league)}",
            json={"query": query, "sort": {"price": "asc"}},
        )
        items: List[Dict[str, Any]] = []
        ids = (found.get("result") or [])[: min(limit, MAX_LISTINGS)]
        if ids:
            details = await self._request(
                "fetch",
                "GET",
                f"/fetch/{','.join(ids)}",
                params={"query": found["id"], "realm": "poe2"},
            )
            items = [parse_listing(entry) for entry in details.get("result") or [] if entry]
        return {
            "total": found.get("total", len(items)),
            "url": f"{SITE}/trade2/search/poe2/{quote(league)}/{found.get('id')}",
            "items": items,
        }


def _pause_after(response: httpx.Response) -> float:
    """Seconds until the next request of this kind may go out, from the site's limit headers.

    A rule reads "5:10:60": 5 requests in 10 s, or a block of 60 s. The state reads "4:10:0":
    4 used, and 0 s of a running block.
    """
    pause = 0.0
    if response.status_code == 429:
        retry = response.headers.get("Retry-After", "")
        pause = float(retry) if retry.isdigit() else 60.0
    for rule_name in response.headers.get("X-Rate-Limit-Rules", "").split(","):
        limits = response.headers.get(f"X-Rate-Limit-{rule_name.strip()}", "")
        states = response.headers.get(f"X-Rate-Limit-{rule_name.strip()}-State", "")
        for limit, state in zip(limits.split(","), states.split(",")):
            try:
                allowed, period, _ = map(int, limit.split(":"))
                used, _, blocked = map(int, state.split(":"))
            except ValueError:
                continue
            pause = max(pause, blocked, period if used >= allowed - 1 else 0)
    return pause


def _property_text(name: str, values: List[Any]) -> str:
    """ "Armour" + 695 -> "Armour 695"; "Lasts {0} Seconds" + 4 -> "Lasts 4 Seconds"."""
    text = plain_text(name)
    if "{0}" not in text:
        return f"{text} {values[0]}"
    for position, value in enumerate(values):
        text = text.replace(f"{{{position}}}", str(value))
    return text


def parse_listing(entry: Dict[str, Any]) -> Dict[str, Any]:
    """One listing without the seller: the link leads to the seller."""
    item = entry.get("item") or {}
    price = (entry.get("listing") or {}).get("price") or {}
    mods = []
    for group in MOD_GROUPS:
        for mod in item.get(f"{group}Mods") or []:
            text = plain_text(mod.get("description", "") if isinstance(mod, dict) else str(mod))
            mods.append(text if group == "explicit" else f"{text} ({group})")
    properties = [
        _property_text(prop["name"], [value[0] for value in prop["values"]])
        for prop in item.get("properties") or []
        if prop.get("name") and prop.get("values")
    ]
    return {
        "name": item.get("name") or "",
        "type": item.get("typeLine") or item.get("baseType") or "",
        "item_level": item.get("ilvl"),
        "corrupted": bool(item.get("corrupted")),
        "price": f"{price['amount']:g} {price.get('currency')}" if price.get("amount") else None,
        "properties": properties,
        "mods": mods,
    }
