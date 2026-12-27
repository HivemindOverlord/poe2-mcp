"""Builds this server has read, each under a short id that tools take instead of the build.

import_pob returns about 40,000 characters. Handing them to the next tool meant that the
AI wrote all of it again, and whatever it shortened was missing from the answer or the export.

    import_pob / export_pob / pob_get_build -> KnownBuilds.remember() -> "build-3f9a2c"
    any tool with build_id -> KnownBuilds.fill() -> the arguments that tool expects

Kept in memory only. The id comes from the content, so reading the same build again after a
restart gives the same id.
"""

from __future__ import annotations

import copy
import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

try:
    from .reply_view import complete
except ImportError:  # direct execution
    from src.pob.reply_view import complete  # type: ignore

MAX_BUILDS = 20

# Tools that take the parsed build, and the argument they take it in.
_PARSED = {
    "export_pob": "character_data",
    "validate_build_constraints": "character_data",
    "reconcile_defensive_stats": "pob_build",
}
# Tools that take the build as text; one of these arguments wins over build_id.
_AS_TEXT = {
    "import_pob": ("pob_file_path", "pob_xml", "pob_code"),
    "pob_load_build": ("xml", "code", "pob_file_path"),
    "pob_attribute_damage": ("xml", "code", "pob_file_path"),
}
_PASSIVES = "analyze_passive_tree"

BUILD_ID_TOOLS = (*_PARSED, *_AS_TEXT, _PASSIVES)
OTHER_TOOLS = tuple(name for name in BUILD_ID_TOOLS if name != "import_pob")

BUILD_ID_OPTION = {
    "type": "string",
    "description": (
        "Id of a build this server has read, from the reply of import_pob, export_pob or "
        "pob_get_build. Use it instead of repeating the build."
    ),
}

# The parts of import_pob output that change what the tools answer.
_PARTS = ("items", "skills", "tree", "config", "stats")


@dataclass
class _Known:
    xml: str
    data: Optional[Dict[str, Any]] = None


class KnownBuilds:
    """The last MAX_BUILDS builds by id."""

    def __init__(self, parse: Callable[[str], Dict[str, Any]]) -> None:
        self._parse = parse
        self._builds: "OrderedDict[str, _Known]" = OrderedDict()

    def remember(self, xml: str, data: Optional[Dict[str, Any]] = None) -> str:
        build_id = "build-" + hashlib.sha256(xml.encode("utf-8", "replace")).hexdigest()[:8]
        self._builds[build_id] = _Known(xml, copy.deepcopy(data))
        self._builds.move_to_end(build_id)
        while len(self._builds) > MAX_BUILDS:
            self._builds.popitem(last=False)
        return build_id

    def _find(self, build_id: Any) -> _Known:
        known = self._builds.get(str(build_id).strip().strip("`"))
        if known:
            return known
        have = ", ".join(reversed(self._builds)) or "none yet"
        raise ValueError(
            f"No build with the id '{str(build_id)[:40]}'. Ids are lost when the server "
            f"restarts; read the build again with import_pob. Known ids: {have}."
        )

    def parsed(self, build_id: Any) -> Dict[str, Any]:
        """A copy of the import_pob output, with nothing shortened."""
        known = self._find(build_id)
        if known.data is None:
            known.data = self._parse(known.xml)
        return copy.deepcopy(known.data)

    def fill(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """The arguments with build_id replaced by the build. ValueError for an unknown id."""
        build_id = arguments.get("build_id")
        if tool not in BUILD_ID_TOOLS:
            return arguments
        if not build_id:
            given = arguments.get(_PARSED.get(tool, ""))
            if not _is_import(given):
                return arguments
            known = self._builds.get(given["build_id"])
            stored = self.parsed(given["build_id"]) if known else None
            return {**arguments, _PARSED[tool]: complete(given, stored)}
        filled = {key: value for key, value in arguments.items() if key != "build_id"}
        if tool in _AS_TEXT:
            names = _AS_TEXT[tool]
            if not any(filled.get(name) for name in names):
                filled["pob_xml" if "pob_xml" in names else "xml"] = self._find(build_id).xml
            return filled
        build = self.parsed(build_id)
        if tool == _PASSIVES:
            tree = build.get("tree") or {}
            if not filled.get("node_ids"):
                filled["node_ids"] = [
                    *(tree.get("allocated_nodes") or []),
                    *(tree.get("ascendancy_nodes") or []),
                ]
            filled["ascendancy"] = filled.get("ascendancy") or build.get("ascendancy")
            return filled
        changes = filled.get(_PARSED[tool])
        filled[_PARSED[tool]] = {
            **build,
            **(complete(changes, build) if isinstance(changes, dict) else {}),
        }
        return filled

    def missing_parts(self, tool: str, arguments: Dict[str, Any]) -> str:
        """A warning when a build passed in full is not the one import_pob returned."""
        given = arguments.get(_PARSED.get(tool, ""))
        if arguments.get("build_id") or not isinstance(given, dict):
            return ""
        if not isinstance((given.get("stats") or {}), dict) or "main_socket_group" not in given:
            return ""  # stats typed in by hand, or poe.ninja data
        build_id = given.get("build_id")
        known = self._builds.get(build_id) if isinstance(build_id, str) else None
        original = self.parsed(build_id) if known else {}
        problems = [_difference(part, given, original) for part in _PARTS]
        found = [problem for problem in problems if problem]
        if not found:
            return ""
        use = f"`build_id`: `{build_id}`" if known else "the `build_id` from import_pob"
        return (
            f"> **This build is not the whole import:** {'; '.join(found)}. The answer is about "
            f"the build as passed. If that was not intended, pass {use} instead of the build."
        )


def _is_import(given: Any) -> bool:
    """True for a build passed as import_pob returned it."""
    return isinstance(given, dict) and isinstance(given.get("build_id"), str)


def _difference(part: str, given: Dict[str, Any], original: Dict[str, Any]) -> str:
    here, there = given.get(part), original.get(part)
    if not here:
        # Only "tree", "skills" and "stats" are never empty in a real build
        needed = there if original else part != "config" and part not in given
        return f"`{part}` is missing" if needed else ""
    if isinstance(there, list) and isinstance(here, list) and len(here) < len(there):
        return f"`{part}` has {len(here)} of {len(there)} entries"
    if isinstance(there, dict) and isinstance(here, dict) and set(there) - set(here):
        return f"`{part}` lacks {len(set(there) - set(here))} of {len(there)} values"
    if part == "tree" and isinstance(here, dict) and isinstance(there, dict):
        nodes: List[int] = here.get("allocated_nodes") or []
        whole: List[int] = there.get("allocated_nodes") or []
        if len(nodes) < len(whole):
            return f"`tree` has {len(nodes)} of {len(whole)} passives"
    return ""


def id_note(build_id: str) -> str:
    """What the tools that return a build say about its id."""
    return (
        f"**Build id:** `{build_id}`. Pass it as `build_id` to {', '.join(OTHER_TOOLS)} "
        "instead of repeating the build."
    )
