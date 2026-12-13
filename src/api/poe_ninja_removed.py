"""
poe.ninja functions this MCP no longer calls.

poe.ninja put its character-model and builds-search endpoints behind
Cloudflare protection that refuses automated clients (HTTP 403 on the
``/api/protected/...`` paths since PoE2 1.0), and its API docs
(https://poe.ninja/docs/api) list every non-economy endpoint as internal and
not for third-party use. The MCP does not work around that. Tools that
depended on those endpoints now return the notice below instead of making
the request.

Removed (no request is made any more):
  * character model  /api/protected/characters/poe2/profile/characters/.../model/{v}
      -> analyze_character, import_poe_ninja_url, get_pob_code, and the
         user-character half of compare_to_top_players
  * builds search    /api/protected/poe2/builds/{version}/search
      -> the ladder half of compare_to_top_players

Dependency-free on purpose so every layer (API clients, fetcher, MCP
handlers, tests) can import it without pulling in httpx.
"""

from __future__ import annotations

# Status value set on PoeNinjaAPI.model_status / LadderClient.last_status.
STATUS_REMOVED = "removed"

POE_NINJA_REMOVED_TITLE = "poe.ninja no longer allows this function"

POE_NINJA_REMOVED_MESSAGE = (
    "poe.ninja no longer allows this function. Its character and builds endpoints "
    "are now behind Cloudflare protection that blocks automated clients, and "
    "poe.ninja's API docs list them as internal, not for third-party use, so this "
    "MCP no longer calls them."
)

POE_NINJA_REMOVED_WORKAROUND = (
    "Workaround: open the character on poe.ninja in your browser (or in Path of "
    "Building), copy its Path of Building export code, and run `import_pob` with "
    "it. Every analysis tool works from that."
)

# One-line prefix for MCP tool descriptions of stubbed tools.
POE_NINJA_REMOVED_TOOL_NOTE = (
    "DISABLED: poe.ninja no longer allows this function (Cloudflare-protected, "
    "not for third-party use). Calling it returns a notice that points to "
    "`import_pob`; no request is sent to poe.ninja."
)


def poe_ninja_removed_markdown(details: str = "") -> str:
    """Player-facing stub body: title, reason, workaround, optional details."""
    out = f"# {POE_NINJA_REMOVED_TITLE}\n\n{POE_NINJA_REMOVED_MESSAGE}\n\n"
    if details:
        out += f"{details.strip()}\n\n"
    out += f"{POE_NINJA_REMOVED_WORKAROUND}\n"
    return out
