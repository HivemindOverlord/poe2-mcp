"""
Finds damaged game-data files, so that no tool gives a wrong answer in silence.

Most loaders log a file they cannot read and go on without it. A file cut off by a full
disk or an interrupted update then shows up as "0 keystones" or "no such unique".

    RUNTIME_FILES --problems()--> {file: what is wrong} --warning()--> note in every reply
    check_for_updates(apply=true) --> update_manager.repair_damaged_data()

A file is read once; after that only its time and size are looked at.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"

# Every file a tool needs, and what it holds. All of them come with the server.
RUNTIME_FILES = {
    "psg_passive_nodes.json": "passive tree nodes",
    "game/passive_tree/tree.json": "passive tree",
    "game/passive_tree/allocation_rules.json": "passive tree rules",
    "game/ascendancies/ascendancies.json": "ascendancies",
    "game/ascendancies/nodes.json": "ascendancy nodes",
    "game/base_items/base_items.json": "base items",
    "game/base_items/base_item_details.json": "base item details",
    "game/uniques/uniques.json": "unique items",
    "game/mods/mods.json": "item mods",
    "game/mods/mod_rules.json": "rules for item mods",
    "game/mods/spawn_tags.json": "which items can have a mod",
    "game/skill_gems/skill_gems.json": "skill gems",
    "game/skill_gems/skill_gems_v2.json": "skill damage",
    "game/skill_gems/granted_skills.json": "skills from items and passives",
    "game/skill_gems/support_rules.json": "rules for support gems",
    "game/skill_gems/metadata.json": "patch of the skill data",
    "game/support_gems/support_gems.json": "support gems",
    "game/stats/stats.json": "stat names",
    "game/gameconstants/gameconstants.json": "game constants",
    "game/keywords/keywords.json": "in-game definitions",
    "game/resistance_penalty/resistance_penalty.json": "resistance penalty per area level",
    "game/version.json": "data version",
}

# These do not read the files above, so their replies stay free of the warning.
TOOLS_WITHOUT_GAME_DATA = frozenset(
    {
        "check_for_updates",
        "clear_cache",
        "report_error",
        "get_game_config",
        "get_pob_code",
        "pob_status",
        "pob_install_addon",
        "pob_get_build",
        "pob_get_calcs",
        "pob_get_passive_tree",
        "pob_load_build",
    }
)


class DataHealth:
    """Checks the data files. ``needs_restart`` lists files repaired since they were bad."""

    def __init__(self, folder: Optional[Path] = None) -> None:
        self.folder = folder or DATA_DIR
        self._checked: Dict[str, Tuple[Optional[Tuple[int, int]], str]] = {}
        self._was_bad: set = set()

    def problems(self) -> Dict[str, str]:
        """{file: what is wrong with it}, empty when all is well."""
        found = {}
        for name in RUNTIME_FILES:
            path = self.folder / name
            try:
                stat = path.stat()
                key: Optional[Tuple[int, int]] = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                key = None
            if name not in self._checked or self._checked[name][0] != key:
                self._checked[name] = (key, self._read(path) if key else "is missing")
            problem = self._checked[name][1]
            if problem:
                found[name] = problem
                if name not in self._was_bad:
                    logger.error("Game data file %s %s", path, problem)
                self._was_bad.add(name)
        return found

    @staticmethod
    def _read(path: Path) -> str:
        """What is wrong with one file, or ""."""
        try:
            if path.stat().st_size == 0:
                return "is empty"
            content = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError:  # not JSON, or not UTF-8
            return "is damaged or cut off"
        except OSError as e:
            return f"cannot be read ({e.strerror or e})"
        return "" if content else "has no content"

    def needs_restart(self) -> List[str]:
        """Files that are fine again, but were read while they were bad."""
        return sorted(self._was_bad - set(self.problems()))

    def warning(self) -> Optional[str]:
        """The note for a reply, or None when the data is fine."""
        bad = self.problems()
        if bad:
            names = "; ".join(f"data/{n} ({RUNTIME_FILES[n]}) {why}" for n, why in bad.items())
            return (
                f"WARNING: game data on this PC is damaged: {names}. Answers that need this data "
                "are wrong or incomplete, also when they only say that something was not found. "
                "Do not rely on them. To repair it, ask the user for permission and call "
                "check_for_updates with apply=true, then restart the server."
            )
        repaired = self.needs_restart()
        if repaired:
            return (
                f"WARNING: repaired game data is not loaded yet: {', '.join(repaired)}. "
                "Restart the MCP server; until then answers can be wrong or incomplete."
            )
        return None
