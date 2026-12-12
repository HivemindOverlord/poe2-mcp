"""
Tests for the recovered poe.ninja builds-list / ladder client (#61).

All decode tests run against the recorded fixture
(tests/fixtures/ninja_builds_search_roa.pb, captured 2026-06-13) — no
live API in CI. The 0.5 'death' of this API was a protobuf encoding
migration; these tests lock the recovered wire understanding.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.api.poe_ninja_ladder import (
    LadderClient,
    decode_search_response,
    parse_message,
)

FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "ninja_builds_search_roa.pb"


@pytest.fixture(scope="module")
def payload():
    return FIXTURE.read_bytes()


def test_fixture_decodes(payload):
    d = decode_search_response(payload)
    assert d["total"] == 124242  # RoA builds indexed at capture
    assert len(d["rows"]) == 100  # one full ladder page
    assert "name" in d["columns"] and "dps" in d["columns"]


def test_row_shape(payload):
    d = decode_search_response(payload)
    r0 = d["rows"][0]
    assert r0["name"] == "ResurrectGodAura"
    assert r0["account"] == "heygyus-0416"
    assert r0["level"] == 100
    assert isinstance(r0["life"], int)
    assert isinstance(r0["energyshield"], int)
    assert isinstance(r0["ehp"], str)  # display string ('31k')


def test_rows_substantially_named(payload):
    """A few ladder entries have privacy-hidden names (None) but carry
    full stats — 97/100 named in the capture. All rows must carry
    account + level regardless."""
    d = decode_search_response(payload)
    named = [r for r in d["rows"] if r.get("name")]
    assert len(named) >= 95
    with_account = [r for r in d["rows"] if r.get("account")]
    assert len(with_account) >= 95  # accounts can be hidden too
    assert all(isinstance(r.get("level"), int) for r in d["rows"])


def test_parse_message_rejects_garbage():
    assert parse_message(b"\x00\x00\x00\x00") is None
    assert parse_message(b"\xff" * 16) is None


def test_decode_rejects_non_search_payload():
    with pytest.raises(ValueError):
        decode_search_response(b"\x08\x01")  # bare varint field, no envelope


@pytest.mark.asyncio
async def test_ladder_client_decodes_via_stub():
    """Client plumbing test with a stubbed transport — no network."""

    class _Resp:
        status_code = 200
        content = FIXTURE.read_bytes()

        def json(self):
            return {
                "snapshotVersions": [
                    {"url": "runesofaldur", "version": "v1", "snapshotName": "runes-of-aldur"}
                ]
            }

    class _Client:
        async def get(self, url, **kw):
            return _Resp()

        async def aclose(self):
            pass

    class _RL:
        async def acquire(self):
            return None

    lc = LadderClient(rate_limiter=_RL(), client=_Client())
    rows = await lc.top_builds("runesofaldur", class_name="Lich")
    assert len(rows) == 100
    assert rows[0]["name"] == "ResurrectGodAura"


# ---------------------------------------------------------------------------
# 1.0 discovery (recorded 2026-12-12, launch day +1): snapshot-versions is
# the new home of snapshot discovery; index-state lost snapshotVersions; the
# search moved to the Cloudflare-protected /api/protected/ path.
# ---------------------------------------------------------------------------

import json  # noqa: E402

from src.api.poe_ninja_ladder import (  # noqa: E402
    STATUS_BLOCKED,
    STATUS_NO_SNAPSHOT,
    STATUS_NOT_FOUND,
    STATUS_OK,
    parse_build_index_state,
    pick_current_build_league,
    pick_snapshot,
)

FIX_1_0 = PROJECT_ROOT / "tests" / "fixtures" / "ninja_1_0"


def _load(name):
    return json.loads((FIX_1_0 / name).read_text(encoding="utf-8"))


def test_pick_snapshot_from_1_0_snapshot_versions():
    snap = pick_snapshot(_load("snapshot_versions_cow.json"), "conquerorsofwraeclast")
    assert snap["snapshotName"] == "conquerors-of-wraeclast"
    assert snap["passiveTree"] == "PassiveTree-1.0"
    assert len(snap["version"]) == 64  # sha256-style hex version


def test_pick_snapshot_handles_missing_and_bad_shapes():
    assert pick_snapshot([], "x") is None
    assert pick_snapshot({"not": "a list"}, "x") is None
    assert pick_snapshot(_load("snapshot_versions_cow.json"), "standard") is None


def test_index_state_1_0_has_no_snapshot_versions():
    """Locks the 1.0 regression that broke the old discovery path."""
    idx = _load("index_state.json")
    assert "snapshotVersions" not in idx
    assert set(idx) == {"economyLeagues", "oldEconomyLeagues", "buildLeagues", "oldBuildLeagues"}


def test_pick_current_build_league_skips_hc_and_private():
    lg = pick_current_build_league(_load("index_state.json"))
    assert lg["url"] == "conquerorsofwraeclast"
    assert (
        pick_current_build_league(
            {"buildLeagues": [{"url": "pl12345", "indexed": True}, {"url": "standard"}]}
        )["url"]
        == "standard"
    )
    assert pick_current_build_league({}) is None


def test_parse_build_index_state():
    ov = parse_build_index_state(_load("build_index_state.json"), "conquerorsofwraeclast")
    assert ov["league"] == "Conquerors of Wraeclast"
    assert ov["total"] == 104459
    assert ov["classes"][0] == {"class": "Duelist", "percentage": pytest.approx(9.2572, rel=1e-3)}
    assert len(ov["classes"]) == 10
    assert parse_build_index_state(_load("build_index_state.json"), "nosuchleague") is None


class _R:
    def __init__(self, status, payload=None, content=b""):
        self.status_code = status
        self._payload = payload
        self.content = content

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _RL:
    async def acquire(self):
        return None


class _RoutedClient:
    """Routes by path fragment; records requested URLs."""

    def __init__(self, routes):
        self.routes = routes
        self.requested = []

    async def get(self, url, params=None, **kw):
        self.requested.append(url)
        for frag, resp in self.routes:
            if frag in url:
                return resp
        return _R(404)

    async def aclose(self):
        pass


def _client_1_0(search_status=403):
    return _RoutedClient(
        [
            ("/data/snapshot-versions", _R(200, _load("snapshot_versions_cow.json"))),
            ("/data/build-index-state", _R(200, _load("build_index_state.json"))),
            ("/data/index-state", _R(200, _load("index_state.json"))),
            (
                "/api/protected/poe2/builds/",
                _R(search_status, content=FIXTURE.read_bytes() if search_status == 200 else b""),
            ),
        ]
    )


@pytest.mark.asyncio
async def test_get_snapshot_uses_snapshot_versions():
    client = _client_1_0()
    lc = LadderClient(rate_limiter=_RL(), client=client)
    snap = await lc.get_snapshot("conquerorsofwraeclast")
    assert snap["passiveTree"] == "PassiveTree-1.0"
    assert lc.last_status == STATUS_OK
    assert "/poe2/api/data/snapshot-versions" in client.requested[0]
    # cached per slug: no second request
    await lc.get_snapshot("conquerorsofwraeclast")
    assert len(client.requested) == 1


@pytest.mark.asyncio
async def test_search_blocked_degrades_with_status():
    lc = LadderClient(rate_limiter=_RL(), client=_client_1_0(search_status=403))
    rows = await lc.top_builds("conquerorsofwraeclast")
    assert rows == []
    assert lc.last_status == STATUS_BLOCKED
    assert "protected against automated clients" in lc.status_message()


@pytest.mark.asyncio
async def test_search_succeeds_on_protected_path_when_served():
    """If poe.ninja ever serves the 1.0 path to us, decoding just works."""
    lc = LadderClient(rate_limiter=_RL(), client=_client_1_0(search_status=200))
    rows = await lc.top_builds("conquerorsofwraeclast")
    assert len(rows) == 100
    assert lc.last_status == STATUS_OK


@pytest.mark.asyncio
async def test_no_snapshot_reports_not_published_yet():
    client = _RoutedClient(
        [
            ("/data/snapshot-versions", _R(200, [])),
            ("/data/index-state", _R(200, _load("index_state.json"))),
        ]
    )
    lc = LadderClient(rate_limiter=_RL(), client=client)
    assert await lc.top_builds("conquerorsofwraeclast") == []
    assert lc.last_status == STATUS_NO_SNAPSHOT
    assert "hasn't published ladder data" in lc.status_message()


@pytest.mark.asyncio
async def test_search_all_paths_404_is_not_found():
    client = _RoutedClient(
        [("/data/snapshot-versions", _R(200, _load("snapshot_versions_cow.json")))]
    )
    lc = LadderClient(rate_limiter=_RL(), client=client)
    assert await lc.search("conquerorsofwraeclast") is None
    assert lc.last_status == STATUS_NOT_FOUND
    assert sum("/search" in u for u in client.requested) == 2  # current + legacy


@pytest.mark.asyncio
async def test_passive_tree_tag_for_current_league():
    lc = LadderClient(rate_limiter=_RL(), client=_client_1_0())
    tag = await lc.get_passive_tree_tag()
    assert tag == {
        "tag": "PassiveTree-1.0",
        "league": "Conquerors of Wraeclast",
        "slug": "conquerorsofwraeclast",
    }


@pytest.mark.asyncio
async def test_passive_tree_tag_none_when_unpublished():
    client = _RoutedClient(
        [
            ("/data/snapshot-versions", _R(200, [])),
            ("/data/index-state", _R(200, _load("index_state.json"))),
        ]
    )
    lc = LadderClient(rate_limiter=_RL(), client=client)
    assert await lc.get_passive_tree_tag() is None


@pytest.mark.asyncio
async def test_league_overview():
    lc = LadderClient(rate_limiter=_RL(), client=_client_1_0())
    ov = await lc.get_league_overview("conquerorsofwraeclast")
    assert ov["total"] == 104459


@pytest.mark.network
@pytest.mark.asyncio
async def test_live_snapshot_versions_1_0():
    """Live: poe.ninja still serves 1.0 snapshot discovery + a tree tag."""
    lc = LadderClient()
    try:
        snap = await lc.get_snapshot("conquerorsofwraeclast")
        tag = await lc.get_passive_tree_tag()
    finally:
        await lc.close()
    assert snap and snap.get("version")
    assert tag and tag["tag"].startswith("PassiveTree-")
