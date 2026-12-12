"""
poe.ninja PoE2 builds-list / ladder client (issue #61 revival).

History: the 0.5 Astro migration was declared to have killed the
builds-list API ("NO WORKAROUND", CLAUDE.md CRITICAL #4). It hadn't —
the endpoints moved to protobuf responses, so every JSON-shaped probe
read garbage. Endpoint shapes were recovered from poe.ninja's live JS
bundles (2026-06-13) and the wire format reverse-engineered from
captured payloads (fixture: tests/fixtures/ninja_builds_search_roa.pb).

Endpoint map (re-mined from the live _astro bundles 2026-12-12, 1.0 launch):
    GET /poe2/api/data/snapshot-versions?league=<slug>
                                                    -> JSON [{url, name, version,
                                                       snapshotName, passiveTree,
                                                       overviewType, timeMachineLabels}]
         (1.0 home of snapshot discovery; index-state no longer carries
          snapshotVersions — kept below as the legacy fallback)
    GET /poe2/api/data/build-index-state            -> JSON leagueBuilds[]
                                                       {leagueUrl, total, statistics[class %]}
    GET /poe2/api/data/index-state                  -> JSON league lists
                                                       (legacy: snapshotVersions[])
    GET /api/protected/poe2/builds/{version}/search -> protobuf (columnar). 1.0 path.
         Cloudflare-blocks non-browser clients (HTTP 403 "Sorry, you have
         been blocked") — we do NOT work around that; it degrades to the
         build-index-state class overview with a player-facing message.
    GET /poe2/api/builds/{version}/search           -> legacy 0.5 path (404 at 1.0)
         params: overview=<snapshotName>, plus optional filters that all
         work as plain query params: name=, class=, sort=, ...
    GET /api/lookup/poe2/builds/dictionary/{hash}   -> string tables
    GET /api/lookup/poe2/builds/{version}/tooltip   -> per-row tooltip

Search response anatomy (decoded, see tests for fixture-locked shape):
    envelope (field 1) {
        1: total result count (varint)        e.g. 124,242 RoA builds
        2-4, 6-10: facet / UI definitions
        5 (repeated): COLUMN data block {
            1: column name (str)              'name', 'level', 'dps', ...
            2 (repeated x100): cell {
                1: display string             'ResurrectGodAura', '143k'
                2: numeric value (varint)     level/life/ES raw numbers
                3: packed dictionary indices  skills/keypassives refs
            }
        }
        11 (repeated): column catalog (incl. per-skill 'dps-*' columns)
    }

The decode is a generic protobuf wire walk — no .proto schema, no
protobuf dependency. Columns pivot to row dicts on extraction.

Policy note: poe.ninja CHARACTER/BUILD data is an allowed source
(player data, not game mechanics).
"""

from __future__ import annotations

import logging
import struct
from typing import Any, Dict, List, Optional, Tuple

import httpx

try:
    from .rate_limiter import RateLimiter
except ImportError:
    from src.api.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)

ParsedField = Tuple[int, Any, Any]  # (field_no, wire_kind, value)


# ---------------------------------------------------------------------------
# Protobuf wire primitives (schema-less)
# ---------------------------------------------------------------------------


def _varint(buf: bytes, i: int, n: int):
    v, shift = 0, 0
    while i < n:
        b = buf[i]
        v |= (b & 0x7F) << shift
        i += 1
        if not b & 0x80:
            return v, i
        shift += 7
    return None, i


def parse_message(buf: bytes, depth: int = 0, max_depth: int = 10) -> Optional[List[ParsedField]]:
    """Parse a protobuf message without a schema.

    Length-delimited chunks are recursively tried as nested messages
    first, then as UTF-8 strings, else kept as raw bytes. Returns None
    when the buffer is not a valid message (the caller's signal to treat
    the chunk as a leaf)."""
    out: List[ParsedField] = []
    i, n = 0, len(buf)
    while i < n:
        tag, i = _varint(buf, i, n)
        if tag is None or tag == 0:
            return None
        field, wire = tag >> 3, tag & 7
        if field == 0 or field > 4000:
            return None
        if wire == 0:
            v, i = _varint(buf, i, n)
            if v is None:
                return None
            out.append((field, "int", v))
        elif wire == 1:
            if i + 8 > n:
                return None
            out.append((field, "f64", struct.unpack_from("<d", buf, i)[0]))
            i += 8
        elif wire == 2:
            ln, i = _varint(buf, i, n)
            if ln is None or i + ln > n:
                return None
            chunk = buf[i : i + ln]
            i += ln
            sub = (
                parse_message(chunk, depth + 1, max_depth)
                if (depth < max_depth and len(chunk) > 1)
                else None
            )
            if sub is not None:
                out.append((field, "msg", sub))
            else:
                try:
                    out.append((field, "str", chunk.decode("utf-8")))
                except UnicodeDecodeError:
                    out.append((field, "bytes", chunk))
        elif wire == 5:
            if i + 4 > n:
                return None
            out.append((field, "f32", struct.unpack_from("<f", buf, i)[0]))
            i += 4
        else:
            return None
    return out


# ---------------------------------------------------------------------------
# Columnar search-response decoding
# ---------------------------------------------------------------------------


def decode_search_response(payload: bytes) -> Dict[str, Any]:
    """Decode a /builds/{version}/search response into rows.

    Returns {"total": int, "columns": [names], "rows": [dicts]}.
    Cell semantics per column: display string when present, else the
    numeric value; multi-value dictionary-index cells are surfaced as
    raw index bytes under '<col>_refs' (resolution via the dictionary
    endpoint is a follow-up; names/levels/defences/dps displays are
    fully usable without it)."""
    msg = parse_message(payload)
    if not msg or msg[0][1] != "msg":
        raise ValueError("unrecognized search response shape")
    env = msg[0][2]

    total = next((v for f, k, v in env if f == 1 and k == "int"), None)
    columns: Dict[str, List[Any]] = {}
    order: List[str] = []

    for f, kind, value in env:
        if f != 5 or kind != "msg":
            continue
        col_name = next((v for ff, kk, v in value if ff == 1 and kk == "str"), None)
        if not col_name:
            continue
        # 'ehp' appears twice (ehp + tooltip variant) — keep first
        if col_name in columns:
            col_name = f"{col_name}_2"
        cells: List[Any] = []
        refs: List[Any] = []
        for ff, kk, cell in value:
            if ff != 2:
                continue
            if kk == "msg":
                display = next((v for g, w, v in cell if g == 1 and w == "str"), None)
                number = next((v for g, w, v in cell if g == 2 and w == "int"), None)
                ref = next((v for g, w, v in cell if g == 3 and w in ("str", "bytes")), None)
                cells.append(display if display is not None else number)
                refs.append(ref)
            else:
                # bare str/empty cell
                cells.append(cell if kk == "str" else None)
                refs.append(None)
        columns[col_name] = cells
        order.append(col_name)
        if any(r is not None for r in refs):
            columns[col_name + "_refs"] = refs

    row_count = max((len(v) for k, v in columns.items() if not k.endswith("_refs")), default=0)
    rows: List[Dict[str, Any]] = []
    for idx in range(row_count):
        row = {}
        for name in order:
            vals = columns.get(name, [])
            row[name] = vals[idx] if idx < len(vals) else None
        rows.append(row)

    return {"total": total, "columns": order, "rows": rows}


# ---------------------------------------------------------------------------
# JSON discovery helpers (pure — fixture-tested)
# ---------------------------------------------------------------------------

# LadderClient.last_status values -> player-facing explanations.
STATUS_OK = "ok"
STATUS_NO_SNAPSHOT = "no_snapshot"
STATUS_BLOCKED = "blocked"
STATUS_NOT_FOUND = "not_found"
STATUS_DECODE_ERROR = "decode_error"
STATUS_HTTP_ERROR = "http_error"

STATUS_MESSAGES: Dict[str, str] = {
    STATUS_NO_SNAPSHOT: (
        "poe.ninja hasn't published ladder data for this league yet "
        "(no builds snapshot exists). New leagues usually get one within a "
        "few hours of launch — try again later."
    ),
    STATUS_BLOCKED: (
        "poe.ninja publishes ladder data for this league, but its builds-search "
        "endpoint is now protected against automated clients (HTTP 403 from "
        "Cloudflare). The MCP will not try to get around that. Only the per-class "
        "population overview is available; browse the full ladder at "
        "https://poe.ninja/poe2/builds."
    ),
    STATUS_NOT_FOUND: (
        "poe.ninja's builds-search endpoint was not found (HTTP 404) — the API "
        "moved again. Tracked at https://github.com/HivemindOverlord/poe2-mcp/issues/61."
    ),
    STATUS_DECODE_ERROR: (
        "poe.ninja returned ladder data in a shape the decoder doesn't recognise."
    ),
    STATUS_HTTP_ERROR: "poe.ninja returned an unexpected HTTP error for the ladder request.",
}

# poe.ninja private leagues use 'pl<digits>' slugs; never pick them as "current".
_PRIVATE_LEAGUE_PREFIX = "pl"


def _is_private_slug(slug: str) -> bool:
    return slug.startswith(_PRIVATE_LEAGUE_PREFIX) and slug[2:].isdigit()


def pick_snapshot(snapshots: Any, league_slug: str) -> Optional[Dict[str, Any]]:
    """Select the snapshot for ``league_slug`` from a snapshot-versions list.

    Works for both the 1.0 ``/data/snapshot-versions`` array and the legacy
    ``index-state.snapshotVersions`` array (same element shape)."""
    if not isinstance(snapshots, list):
        return None
    slug = league_slug.lower()
    return next(
        (s for s in snapshots if isinstance(s, dict) and str(s.get("url", "")).lower() == slug),
        None,
    )


def parse_build_index_state(payload: Any, league_slug: str) -> Optional[Dict[str, Any]]:
    """Extract one league's {league, slug, total, classes[]} from build-index-state."""
    if not isinstance(payload, dict):
        return None
    slug = league_slug.lower()
    for entry in payload.get("leagueBuilds") or []:
        if str(entry.get("leagueUrl", "")).lower() != slug:
            continue
        classes = [
            {"class": s.get("class"), "percentage": s.get("percentage")}
            for s in entry.get("statistics") or []
            if s.get("class")
        ]
        return {
            "league": entry.get("leagueName"),
            "slug": entry.get("leagueUrl"),
            "total": entry.get("total"),
            "frozen": entry.get("frozen", False),
            "classes": classes,
        }
    return None


def pick_current_build_league(index_state: Any) -> Optional[Dict[str, Any]]:
    """The league poe.ninja treats as current: first indexed, softcore,
    non-private entry of ``buildLeagues`` (falls back to the first
    softcore non-private one)."""
    if not isinstance(index_state, dict):
        return None
    leagues = [
        lg
        for lg in index_state.get("buildLeagues") or []
        if isinstance(lg, dict)
        and lg.get("url")
        and not _is_private_slug(str(lg["url"]).lower())
        and not lg.get("hardcore")
    ]
    return next((lg for lg in leagues if lg.get("indexed")), leagues[0] if leagues else None)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class LadderClient:
    """Builds-list / ladder access over the recovered protobuf API.

    Data flow: league slug -> get_snapshot() (snapshot-versions, legacy
    index-state fallback) -> search() (protobuf, current path then legacy)
    -> decode_search_response(). ``last_status`` records why a call came
    back empty so handlers can tell the player instead of returning None
    silently; ``status_message()`` renders it."""

    SNAPSHOT_VERSIONS_PATH = "/poe2/api/data/snapshot-versions"
    INDEX_STATE_PATH = "/poe2/api/data/index-state"
    BUILD_INDEX_STATE_PATH = "/poe2/api/data/build-index-state"
    # Current (1.0) path first, legacy 0.5 path as fallback.
    SEARCH_PATHS = (
        "/api/protected/poe2/builds/{version}/search",
        "/poe2/api/builds/{version}/search",
    )

    def __init__(
        self, rate_limiter: Optional[RateLimiter] = None, client: Optional[httpx.AsyncClient] = None
    ):
        self.base_url = "https://poe.ninja"
        self.rate_limiter = rate_limiter or RateLimiter(rate_limit=20)
        self._client = client
        self._owns_client = client is None
        self._snapshots: Dict[str, Optional[Dict[str, Any]]] = {}
        self._index_state: Optional[Dict[str, Any]] = None
        self.last_status: str = STATUS_OK

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={"User-Agent": "PoE2-MCP-Server/1.0"},
            )
        return self._client

    async def close(self):
        if self._owns_client and self._client is not None:
            await self._client.aclose()

    def status_message(self) -> str:
        """Player-facing explanation of the last failure ('' when OK)."""
        return STATUS_MESSAGES.get(self.last_status, "")

    async def _get_json(self, path: str, params: Optional[Dict[str, str]] = None) -> Any:
        """GET a JSON endpoint; None on non-200 or bad JSON."""
        await self.rate_limiter.acquire()
        url = f"{self.base_url}{path}"
        r = await self.client.get(url, params=params) if params else await self.client.get(url)
        if r.status_code != 200:
            logger.warning(f"{path} returned {r.status_code}")
            return None
        try:
            return r.json()
        except ValueError as e:
            logger.warning(f"{path} returned non-JSON: {e}")
            return None

    async def get_index_state(self) -> Optional[Dict[str, Any]]:
        if self._index_state is None:
            data = await self._get_json(self.INDEX_STATE_PATH)
            self._index_state = data if isinstance(data, dict) else {}
        return self._index_state or None

    async def get_snapshot(self, league_slug: str) -> Optional[Dict[str, Any]]:
        """Resolve a league slug to its current snapshot
        ({version, snapshotName, passiveTree, ...}).

        1.0: /data/snapshot-versions?league=<slug>. Legacy fallback:
        index-state.snapshotVersions (gone at 1.0, kept in case it returns)."""
        slug = league_slug.lower()
        if slug in self._snapshots:
            snap = self._snapshots[slug]
        else:
            listing = await self._get_json(self.SNAPSHOT_VERSIONS_PATH, {"league": slug})
            snap = pick_snapshot(listing, slug)
            if snap is None:
                legacy = await self.get_index_state()
                snap = pick_snapshot((legacy or {}).get("snapshotVersions"), slug)
            self._snapshots[slug] = snap
        self.last_status = STATUS_OK if snap else STATUS_NO_SNAPSHOT
        return snap

    async def search(self, league_slug: str, **filters: str) -> Optional[Dict[str, Any]]:
        """Search the builds list. Filters pass through as query params
        (verified working at 0.5: name=, class=, sort=). Returns the decoded
        {"total", "columns", "rows"} dict, or None (see ``last_status``)."""
        snap = await self.get_snapshot(league_slug)
        if not snap:
            logger.warning(f"no snapshot for league slug '{league_slug}'")
            return None
        params = {"overview": snap.get("snapshotName"), **filters}
        status = STATUS_NOT_FOUND
        for template in self.SEARCH_PATHS:
            await self.rate_limiter.acquire()
            url = self.base_url + template.format(version=snap["version"])
            r = await self.client.get(url, params=params)
            if r.status_code == 200:
                try:
                    result = decode_search_response(r.content)
                except ValueError as e:
                    logger.error(f"search decode failed: {e}")
                    status = STATUS_DECODE_ERROR
                    continue
                self.last_status = STATUS_OK
                return result
            logger.warning(f"builds search returned {r.status_code} at {template}")
            if r.status_code == 403:
                status = STATUS_BLOCKED
            elif r.status_code != 404 and status == STATUS_NOT_FOUND:
                status = STATUS_HTTP_ERROR
        self.last_status = status
        return None

    async def top_builds(
        self, league_slug: str, class_name: Optional[str] = None, sort: str = "level"
    ) -> List[Dict[str, Any]]:
        """First ladder page (100 rows), optionally class-filtered."""
        filters: Dict[str, str] = {"sort": sort}
        if class_name:
            filters["class"] = class_name
        result = await self.search(league_slug, **filters)
        return result["rows"] if result else []

    async def get_league_overview(self, league_slug: str) -> Optional[Dict[str, Any]]:
        """Per-league build count + top-class share from build-index-state.
        Unprotected JSON — the degraded view when search is unavailable."""
        payload = await self._get_json(self.BUILD_INDEX_STATE_PATH)
        return parse_build_index_state(payload, league_slug)

    async def get_passive_tree_tag(
        self, league_slug: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Live PassiveTree tag (e.g. 'PassiveTree-1.0') for a league.

        With no slug, uses poe.ninja's current build league from index-state.
        Returns {tag, league, slug} or None when no snapshot exposes one."""
        league_name = None
        if league_slug is None:
            idx = await self.get_index_state()
            current = pick_current_build_league(idx)
            if current is None:
                # Legacy shape: first non-private snapshot carrying a tag.
                for snap in (idx or {}).get("snapshotVersions") or []:
                    url = str(snap.get("url") or "").lower()
                    if snap.get("passiveTree") and not _is_private_slug(url):
                        return {"tag": snap["passiveTree"], "league": snap.get("name"), "slug": url}
                return None
            league_slug, league_name = current["url"], current.get("name")
        snap = await self.get_snapshot(league_slug)
        if not snap or not snap.get("passiveTree"):
            return None
        return {
            "tag": snap["passiveTree"],
            "league": snap.get("name") or league_name,
            "slug": snap.get("url") or league_slug,
        }
