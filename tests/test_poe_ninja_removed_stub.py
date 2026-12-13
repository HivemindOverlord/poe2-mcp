"""
poe.ninja removed-function stubs, end to end through the real tool handlers.

poe.ninja moved its character model and builds search behind Cloudflare
protection that blocks automated clients (/api/protected/..., 403), and its
API docs list them as internal, not for third-party use. The tools that
depended on them (analyze_character, import_poe_ninja_url, get_pob_code,
compare_to_top_players) now return a "poe.ninja no longer allows this
function" notice and never send a request to those endpoints.

Network is replaced by a recording fake client; any request to a protected
path fails the test.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.api.character_fetcher import CharacterFetcher  # noqa: E402
from src.api.poe_ninja_api import PoeNinjaAPI  # noqa: E402
from src.api.poe_ninja_ladder import LadderClient  # noqa: E402
from src.api.poe_ninja_removed import (  # noqa: E402
    POE_NINJA_REMOVED_TITLE,
    POE_NINJA_REMOVED_TOOL_NOTE,
    STATUS_REMOVED,
    poe_ninja_removed_markdown,
)
from src.mcp_server import PoE2BuildOptimizerMCP  # noqa: E402

REMOVED_TOOLS = (
    "analyze_character",
    "compare_to_top_players",
    "get_pob_code",
    "import_poe_ninja_url",
)


class _RecordingClient:
    """Fails on any request; records what would have been hit."""

    def __init__(self):
        self.requested = []

    def stream(self, _method, url, **kwargs):
        self.requested.append(url)
        raise AssertionError(f"unexpected poe.ninja stream request: {url}")

    async def get(self, url, **kwargs):
        self.requested.append(url)
        raise AssertionError(f"unexpected poe.ninja request: {url}")

    async def post(self, url, **kwargs):
        self.requested.append(url)
        raise AssertionError(f"unexpected poe.ninja request: {url}")

    async def aclose(self):
        return None


class _FakeRateLimiter:
    async def acquire(self):
        return None


def _server() -> PoE2BuildOptimizerMCP:
    """A handler-only server: real PoeNinjaAPI + CharacterFetcher, fake network."""
    api = PoeNinjaAPI.__new__(PoeNinjaAPI)
    api.base_url = "https://poe.ninja"
    api.client = _RecordingClient()
    api.rate_limiter = _FakeRateLimiter()
    api.cache_manager = None

    fetcher = CharacterFetcher.__new__(CharacterFetcher)
    fetcher.cache_manager = None
    fetcher.ninja_api = api
    fetcher.rate_limiter = _FakeRateLimiter()
    fetcher.last_error_message = ""

    async def _no_fallback(*a, **k):
        raise AssertionError("fallbacks must not run when the poe.ninja lookup is removed")

    fetcher.get_character_from_ladder = _no_fallback
    fetcher._scrape_character_direct = _no_fallback

    server = PoE2BuildOptimizerMCP.__new__(PoE2BuildOptimizerMCP)
    server.char_fetcher = fetcher
    server.ehp_calculator = None

    async def _overview(league):
        return "\n## League overview (stubbed)\n"

    server._ladder_overview_markdown = _overview
    return server


def _text(result) -> str:
    assert result and hasattr(result[0], "text"), result
    return result[0].text


def test_removed_stub_markdown_shape():
    md = poe_ninja_removed_markdown("**Character:** X")
    assert md.startswith(f"# {POE_NINJA_REMOVED_TITLE}\n")
    assert "Cloudflare" in md
    assert "**Character:** X" in md
    assert "import_pob" in md


@pytest.mark.asyncio
async def test_analyze_character_removed_stub():
    server = _server()
    text = _text(
        await server._handle_analyze_character(
            {"account": "Acct-1234", "character": "SomeChar", "league": "Standard"}
        )
    )
    assert POE_NINJA_REMOVED_TITLE in text
    assert "SomeChar" in text and "Acct-1234" in text
    assert "import_pob" in text
    assert server.char_fetcher.ninja_api.client.requested == []


@pytest.mark.asyncio
async def test_import_poe_ninja_url_removed_stub_still_parses_url():
    server = _server()
    text = _text(
        await server._handle_import_poe_ninja_url(
            {
                "url": "https://poe.ninja/poe2/profile/Acct-1234/conquerorsofwraeclast"
                "/character/SomeChar"
            }
        )
    )
    assert POE_NINJA_REMOVED_TITLE in text
    assert "SomeChar" in text and "Acct-1234" in text
    assert server.char_fetcher.ninja_api.client.requested == []


@pytest.mark.asyncio
async def test_import_poe_ninja_url_bad_url_unchanged_removed_stub():
    server = _server()
    text = _text(await server._handle_import_poe_ninja_url({"url": "https://example.com/x"}))
    assert "URL Parse Error" in text


@pytest.mark.asyncio
async def test_get_pob_code_removed_stub():
    server = _server()
    text = _text(
        await server._handle_get_pob_code({"account": "Acct-1234", "character": "SomeChar"})
    )
    assert POE_NINJA_REMOVED_TITLE in text
    assert server.char_fetcher.ninja_api.model_status == STATUS_REMOVED
    assert server.char_fetcher.ninja_api.client.requested == []


@pytest.mark.asyncio
async def test_compare_to_top_players_removed_stub_keeps_overview():
    server = _server()
    text = _text(
        await server._handle_compare_to_top_players(
            {"account_name": "Acct-1234", "character_name": "SomeChar"}
        )
    )
    assert POE_NINJA_REMOVED_TITLE in text
    assert "League overview (stubbed)" in text
    assert server.char_fetcher.ninja_api.client.requested == []


@pytest.mark.asyncio
async def test_ladder_search_removed_stub_sends_nothing():
    client = _RecordingClient()
    lc = LadderClient(client=client, rate_limiter=_FakeRateLimiter())
    assert await lc.search("conquerorsofwraeclast", sort="level") is None
    assert await lc.top_builds("conquerorsofwraeclast", class_name="Witch") == []
    assert lc.last_status == STATUS_REMOVED
    assert client.requested == []


def test_removed_stub_tool_descriptions_say_disabled():
    src = (PROJECT_ROOT / "src" / "mcp_server.py").read_text(encoding="utf-8")
    assert POE_NINJA_REMOVED_TOOL_NOTE.startswith("DISABLED: poe.ninja no longer allows")
    for name in REMOVED_TOOLS:
        start = src.index(f'name="{name}"')
        block = src[start : start + 400]
        assert "POE_NINJA_REMOVED_TOOL_NOTE" in block, name
