"""Is the installed game newer than the game data this server ships?

poe.ninja's passive tree tag only changes with a new tree version, so a patch
like 1.0.1 (new passives, changed gems and uniques, tag still "1.0") went
unnoticed. Steam's own build number does change with every patch.

Data flow: Steam appmanifest_2694490.acf (read only) + ``steam_build_id`` in
data/game/version.json -> note_if_game_is_newer() -> health_check,
check_tree_freshness, analyze_passive_tree.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

try:
    from ..api.client_log_reader import _steam_libraries
except ImportError:
    from src.api.client_log_reader import _steam_libraries

APP_ID = "2694490"  # Path of Exile 2
VERSION_JSON = Path(__file__).resolve().parents[2] / "data" / "game" / "version.json"


def installed_build(libraries: Optional[Iterable[Path]] = None) -> Optional[Dict[str, Any]]:
    """{build_id, updated} of the installed Steam game; None when there is none."""
    newest: Optional[Dict[str, Any]] = None
    for library in _steam_libraries() if libraries is None else libraries:
        try:
            text = (Path(library) / "steamapps" / f"appmanifest_{APP_ID}.acf").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            continue
        # Only these two fields: the manifest also names the Steam account.
        build = re.search(r'"buildid"\s+"(\d+)"', text)
        if not build:
            continue
        when = re.search(r'"LastUpdated"\s+"(\d+)"', text)
        updated = None
        if when and int(when[1]):
            updated = datetime.fromtimestamp(int(when[1]), tz=timezone.utc).date().isoformat()
        if newest is None or int(build[1]) > newest["build_id"]:
            newest = {"build_id": int(build[1]), "updated": updated}
    return newest


def note_if_game_is_newer(
    version: Optional[Dict[str, Any]] = None, installed: Optional[Dict[str, Any]] = None
) -> Optional[str]:
    """One sentence when the installed game is newer than the data, else None.

    None also means "cannot tell": no Steam install, or data without a build.
    """
    if version is None:
        try:
            version = json.loads(VERSION_JSON.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    data_build = version.get("steam_build_id")
    installed = installed or installed_build()
    if not data_build or not installed or installed["build_id"] <= int(data_build):
        return None
    when = f" on {installed['updated']}" if installed.get("updated") else ""
    return (
        f"Your game was updated{when} (Steam build {installed['build_id']}), after this game data "
        f"was taken (build {data_build}, {str(version.get('extracted_at', '?'))[:10]}). New or "
        "changed passives, gems, items and mods may be missing or out of date here"
    )
