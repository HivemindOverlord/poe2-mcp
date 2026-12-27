"""
Safe loading and compact reading of the build in a running Path of Building.

Data flow:
    code / XML --checked_xml()--> build XML --load_and_check()--> PoB loads it on its next
    frame --> read back class, level, main skill and DPS --> message for the user
    get_passive_tree reply --format_tree()--> one line per node

PoB cannot undo a bad load: it drops the open build, keeps showing the old numbers under the
new name and can no longer export (Modules/Build.lua LoadDB, 76a451c47). So everything is
checked before PoB is touched, and the build that was open is saved to a file first.
"""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from ..config import CACHE_DIR
    from .attribution import decode_pob_code
    from .client import PoBCommandError, PoBConnectionError, settle_numbers
    from .open_build import write_copy
    from .untrusted_text import MAX_XML_BYTES, check_size
except ImportError:  # direct execution
    from src.config import CACHE_DIR  # type: ignore
    from src.pob.attribution import decode_pob_code  # type: ignore
    from src.pob.client import (  # type: ignore
        PoBCommandError,
        PoBConnectionError,
        settle_numbers,
    )
    from src.pob.open_build import write_copy  # type: ignore
    from src.pob.untrusted_text import MAX_XML_BYTES, check_size  # type: ignore

logger = logging.getLogger(__name__)

REPLACED_DIR = Path(CACHE_DIR) / "pob_replaced_builds"
KEEP_REPLACED = 10

# Defences and costs that get_calcs leaves out; read with get_output, which every addon has.
EXTRA_STATS = (
    "EvadeChance",
    "DeflectChance",
    "Ward",
    "EnergyShieldRecharge",
    "LifeUnreserved",
    "ManaUnreserved",
    "SpiritUnreserved",
    "ManaPerSecondCost",
    "MovementSpeedMod",
    "StunThreshold",
    "ReqStr",
    "ReqDex",
    "ReqInt",
)
# PoE1 leftovers: 0 for every PoE2 build.
DEAD_STATS = ("SpellSuppressionChance", "EnergyShieldRegen")


def checked_xml(text: str) -> str:
    """Build XML from a share code or XML; ValueError says what is wrong with it."""
    text = (text or "").strip()
    if re.match(r"https?://", text):
        raise ValueError("That is a link, not a build code. Open it and paste the code itself.")
    if not text.startswith("<"):
        try:
            text = decode_pob_code(text)
        except (ValueError, UnicodeError) as e:
            raise ValueError(
                "That is not a complete PoB build code. Copy the whole code again."
            ) from e
    check_size(len(text))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"The build XML is damaged: {e}.") from e
    if root.tag == "PathOfBuilding":
        raise ValueError("That is a Path of Exile 1 build. PoB for PoE2 cannot open it.")
    if root.tag != "PathOfBuilding2" or root.find("Build") is None:
        raise ValueError("That is XML, but not a Path of Building (PoE2) build.")
    return text


def read_file(path: str) -> str:
    """Text of a build file; ValueError when it cannot be one."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise ValueError(f"File not found: {file}")
    if file.stat().st_size > MAX_XML_BYTES:
        raise ValueError("That file is too large to be a build.")
    try:
        return file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError("That file cannot be read as text.") from e


def save_open_build(client: Any, folder: Optional[Path] = None) -> Optional[Path]:
    """Write the build open in PoB to a file (PoB does not ask before replacing it).

    Returns None when there is nothing worth saving. Keeps the newest KEEP_REPLACED files.
    """
    folder = folder or REPLACED_DIR
    reply = client.get_build("xml") or {}
    xml = reply.get("xml") or ""
    if "<Item " not in xml and "<Gem " not in xml:
        return None
    return write_copy(xml, reply.get("name"), folder, KEEP_REPLACED)


def _wait_for(client: Any, name: str, timeout: float) -> Dict[str, Any]:
    """Stats of the build called ``name`` once PoB shows it."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if (client.ping() or {}).get("build_name") == name:
                settle_numbers(client)
                return client.get_calcs() or {}
        except (PoBConnectionError, PoBCommandError) as e:
            logger.debug("PoB is still loading: %s", e)
        time.sleep(0.1)
    raise TimeoutError(
        f"Path of Building did not show the build within {timeout:.0f} s. "
        "Look at its window for an error message."
    )


def load_and_check(
    client: Any, xml: str, name: str, timeout: float = 30.0, folder: Optional[Path] = None
) -> str:
    """Load checked XML, wait until PoB shows it, and describe what PoB shows."""
    name = (name or "").strip() or "MCP Build"
    open_name = (client.ping() or {}).get("build_name")
    if open_name == name:  # the name is how a finished load is recognised
        name = f"{name} (2)"
    saved, problem = None, ""
    try:
        saved = save_open_build(client, folder)
    except (OSError, PoBCommandError) as e:
        problem = f"The build that was open could not be saved first: {e}"
    client.load_build(xml=xml, name=name)
    stats = _wait_for(client, name, timeout)

    lines = [
        f"Loaded '{name}' into Path of Building: level {stats.get('level')} "
        f"{stats.get('ascendancy') or stats.get('class')}, main skill "
        f"{stats.get('MainSkill') or 'none'}, CombinedDPS {stats.get('CombinedDPS') or 0:,.0f}."
    ]
    wanted = (ET.fromstring(xml).find("Build").get("level") or "").strip()
    if wanted and stats.get("level") is not None and str(stats["level"]) != wanted:
        lines.append(
            f"Warning: the build file says level {wanted}. Check PoB for an error message."
        )
    if saved:
        lines.append(f"The build that was open ('{open_name}') was saved to {saved}")
    if problem:
        lines.append(problem)
    return "\n".join(lines)


def tidy_stats(calcs: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """get_calcs reply plus EXTRA_STATS, without dead stats, rounded to 2 decimals."""
    merged = {k: v for k, v in calcs.items() if k not in DEAD_STATS}
    merged.update({k: v for k, v in extra.items() if k in EXTRA_STATS and v is not None})
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in sorted(merged.items())}


def format_tree(tree: Dict[str, Any]) -> str:
    """The allocated passives, one line per node, important ones first."""
    nodes: List[Dict[str, Any]] = [
        n
        for n in tree.get("nodes") or []
        if not n.get("isAscendancyStart") and n.get("type") != "ClassStart"
    ]
    sections: Dict[str, List[Dict[str, Any]]] = {
        "Keystones": [],
        "Ascendancy": [],
        "Notables": [],
        "Jewel sockets": [],
        "Small passives": [],
    }
    for node in nodes:
        if node.get("isKeystone"):
            key = "Keystones"
        elif node.get("ascendancyName"):
            key = "Ascendancy"
        elif node.get("isNotable"):
            key = "Notables"
        elif node.get("type") == "Socket":
            key = "Jewel sockets"
        else:
            key = "Small passives"
        sections[key].append(node)
    lines = [
        f"Passive tree from PoB: class {tree.get('class')}, ascendancy "
        f"{tree.get('ascendancy')}, {tree.get('totalPoints')} points, "
        f"{len(tree.get('nodes') or [])} allocated nodes. Each line: node id, name, stats."
    ]
    for title, members in sections.items():
        if not members:
            continue
        lines += ["", f"## {title} ({len(members)})"]
        for n in sorted(members, key=lambda n: (n.get("name") or "", n.get("id") or 0)):
            stats = "; ".join(" ".join(s.split()) for s in n.get("stats") or [])
            lines.append(f"- {n.get('id')} {n.get('name')}" + (f": {stats}" if stats else ""))
    return "\n".join(lines)
