"""
Path of Building (PoE2) MCP Bridge — installation & detection.

This module is the addon's installer (the pob_install_addon tool). It lets the
MCP server (and tests) do three things:

  1. Detect where Path of Building (PoE2) is installed.
  2. Report whether the MCP Bridge addon is deployed AND whether Launch.lua is
     patched to load it.
  3. Install / uninstall the addon programmatically (idempotent, with backup).

The addon "injects" itself into PoB without modifying upstream source files in a
way that survives updates badly: it drops an ``Addons/`` folder (which PoB does
not ship) and adds ONE line to ``Launch.lua`` that ``dofile``s our loader. That
single line is what makes our TCP bridge come up inside PoB's Lua VM.

PoB (PoE2) ships in two directory layouts, and this module supports both:

  * "src" layout — a source-tree checkout (dev clone, some community builds):
    ``<root>/src/Launch.lua`` + ``<root>/src/Addons/``.
  * "root" layout — the packaged Windows release of Path of Building Community
    (PoE2) (e.g. ``%APPDATA%/Path of Building Community (PoE2)``): the built
    Lua bundle is flattened, so ``Launch.lua`` and ``Addons/`` sit directly at
    the install root with no ``src/`` subfolder (#206).

https://github.com/HivemindOverlord/poe2-mcp
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Union

logger = logging.getLogger(__name__)

# The exact loader line injected into Launch.lua. Tab-indented to
# match PoB's source style. Detection keys off the "Addons/init.lua" substring,
# so the surrounding text can change without breaking idempotency.
ADDON_LOADER_LINE = (
    "\tpcall(dofile, GetScriptPath()..'/Addons/init.lua') " "-- MCP Bridge Addon Loader"
)
ADDON_LOADER_MARKER = "Addons/init.lua"

# Anchor we insert the loader after: the end of PoB's main-module Init block.
# This is stable across PoB versions.
PATCH_ANCHOR = "self:ShowErrMsg(\"In 'Init': %s\", errMsg)"

ADDON_FILES = (
    "init.lua",
    "MCPBridge/bridge.lua",
    "MCPBridge/commands.lua",
    "MCPBridge/config.lua",
)

# Copy of PoB's unpatched Launch.lua, kept next to it.
LAUNCH_BACKUP_NAME = "Launch.lua.mcp_backup"


# PoB names itself in Launch.lua; the PoE1 program has no "PoE2" in it.
_APP_NAME = re.compile(r'^APP_NAME\s*=\s*"([^"]*)"', re.MULTILINE)


def _read_lua(path: Path) -> str:
    """File text with every byte kept: line endings, and bytes that are not UTF-8."""
    return path.read_bytes().decode("utf-8", "surrogateescape")


def _write_lua(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8", "surrogateescape"))


def normalize_pob_path(raw: Union[str, Path]) -> Path:
    """The install root for what people paste: quoted, with ~, PoB's .exe, Launch.lua or src/."""
    path = Path(str(raw).strip().strip("\"'")).expanduser()
    if path.is_file():
        path = path.parent
    if path.name.lower() == "src" and (path / "Launch.lua").is_file():
        path = path.parent
    return path


def _is_poe1(pob_path: Path) -> bool:
    """True for the Path of Exile 1 program, which our addon does not support."""
    try:
        name = _APP_NAME.search(_read_lua(_launch_lua_path(pob_path)))
    except OSError:
        return False
    return bool(name) and "PoE2" not in name.group(1)


def _candidate_install_paths() -> List[Path]:
    """Common PoB (PoE2) install locations, plus the
    maintainer's dev clone documented in CLAUDE.md."""
    import os

    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", str(home)))
    localappdata = Path(os.environ.get("LOCALAPPDATA", str(home)))
    candidates = [
        home / "Path of Building (PoE2)",
        localappdata / "Path of Building (PoE2)",
        Path("C:/Path of Building (PoE2)"),
        Path("C:/Program Files/Path of Building (PoE2)"),
        Path("C:/Program Files (x86)/Path of Building (PoE2)"),
        # PoE2-fork community builds sometimes install under these names:
        home / "Path of Building Community (PoE2)",
        localappdata / "Path of Building Community (PoE2)",
        # Packaged Windows release installs here (root Launch.lua layout, #206).
        appdata / "Path of Building Community (PoE2)",
        Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Path of Building (PoE2)",
        # Maintainer dev clone (CLAUDE.md "External File Locations").
        home / "ClaudesPathOfExile2EnhancementService" / "PathOfBuilding-PoE2",
    ]
    return candidates


def _pob_layout(path: Path) -> Optional[str]:
    """
    Detect which directory layout a candidate PoB root uses.

    Returns "src" if ``<path>/src/Launch.lua`` exists (source-tree checkout),
    "root" if ``<path>/Launch.lua`` exists with no src/ subfolder (packaged
    Community PoE2 release, #206), or None if neither is present.

    "src" is checked first: a source checkout's root sometimes also contains
    an unrelated top-level Launch.lua-named file from packaging leftovers, but
    src/Launch.lua is the authoritative signal when both exist.
    """
    try:
        if (path / "src" / "Launch.lua").is_file():
            return "src"
        if (path / "Launch.lua").is_file():
            return "root"
    except OSError:
        pass
    return None


def _is_pob_root(path: Path) -> bool:
    """A PoB install root contains Launch.lua, in either supported layout."""
    return _pob_layout(path) is not None and not _is_poe1(path)


def _launch_lua_path(pob_path: Path, layout: Optional[str] = None) -> Path:
    """Path to Launch.lua for the given (or auto-detected) layout."""
    if layout is None:
        layout = _pob_layout(pob_path) or "src"
    return pob_path / "Launch.lua" if layout == "root" else pob_path / "src" / "Launch.lua"


def _addons_dir(pob_path: Path, layout: Optional[str] = None) -> Path:
    """Path to the Addons/ folder for the given (or auto-detected) layout."""
    if layout is None:
        layout = _pob_layout(pob_path) or "src"
    return pob_path / "Addons" if layout == "root" else pob_path / "src" / "Addons"


def find_pob_installation(extra_paths: Optional[List[Path]] = None) -> Optional[Path]:
    """
    Locate a Path of Building (PoE2) installation.

    Args:
        extra_paths: Additional roots to check first (e.g. a user-supplied path
                     or the POB_PATH env var).

    Returns:
        The PoB install root (the folder whose ``src/Launch.lua`` exists), or
        None if no installation was found.
    """
    import os

    search: List[Path] = []
    if extra_paths:
        search.extend(normalize_pob_path(p) for p in extra_paths)
    env_path = os.environ.get("POB_PATH") or os.environ.get("POE2_POB_PATH")
    if env_path:
        search.append(normalize_pob_path(env_path))
    search.extend(_candidate_install_paths())

    for path in search:
        if _is_pob_root(path):
            logger.info("Found PoB installation: %s", path)
            return path
    logger.info("No PoB installation found in %d candidate paths", len(search))
    return None


def _bundled_addon_source() -> Optional[Path]:
    """
    Locate the addon source (the folder containing init.lua + MCPBridge/).

    Works from a source checkout (pob_addon/src/Addons) and from the packed
    .mcpb bundle, where the addon ships alongside the server tree.
    """
    here = Path(__file__).resolve()
    # src/pob/installer.py -> repo root is parents[2]
    candidates = [
        here.parents[2] / "pob_addon" / "src" / "Addons",  # source checkout
        here.parents[2] / "pob_addon" / "Addons",  # flattened bundle
        here.parents[1] / "pob_addon" / "Addons",  # server-root bundle
    ]
    for c in candidates:
        if (c / "init.lua").is_file() and (c / "MCPBridge" / "bridge.lua").is_file():
            return c
    return None


def outdated_addon_files(pob_path: Path, source_dir: Optional[Path] = None) -> List[str]:
    """Deployed addon files that differ from the ones this server ships (line endings aside)."""
    source_dir = source_dir or _bundled_addon_source()
    if source_dir is None:
        return []
    addons = _addons_dir(pob_path)
    old = []
    for name in ADDON_FILES:
        have, want = addons / name, Path(source_dir) / name
        if have.is_file() and want.is_file():
            if have.read_bytes().split() != want.read_bytes().split():
                old.append(name)
    return old


def bundled_addon_version() -> Optional[str]:
    """MCPConfig.VERSION of the addon this server ships."""
    source_dir = _bundled_addon_source()
    if source_dir is None:
        return None
    text = _read_lua(source_dir / "MCPBridge" / "config.lua")
    found = re.search(r'^MCPConfig\.VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return found.group(1) if found else None


def is_addon_installed(pob_path: Path) -> Dict[str, object]:
    """
    Report addon deployment state for a given PoB install.

    Returns a dict with:
        files_present: bool  — Addons/MCPBridge/{bridge,commands,config}.lua exist
        launch_patched: bool — Launch.lua contains the loader line
        installed: bool      — both of the above (fully wired)
        missing: list[str]   — which expected files are absent
    """
    addons = _addons_dir(pob_path)
    expected = [addons / name for name in ADDON_FILES]
    missing = [str(p) for p in expected if not p.is_file()]
    files_present = not missing

    launch = _launch_lua_path(pob_path)
    launch_patched = False
    if launch.is_file():
        try:
            launch_patched = ADDON_LOADER_MARKER in launch.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError as e:
            logger.warning("Could not read Launch.lua: %s", e)

    return {
        "files_present": files_present,
        "launch_patched": launch_patched,
        "installed": files_present and launch_patched,
        "missing": missing,
    }


def _patch_launch_lua(launch: Path) -> str:
    """
    Idempotently insert the addon loader line into Launch.lua.

    Returns one of: "already_patched", "patched", "anchor_not_found".
    Caller is responsible for backups.
    """
    text = _read_lua(launch)
    if ADDON_LOADER_MARKER in text:
        return "already_patched"

    lines = text.splitlines(keepends=True)
    anchor_idx = next((i for i, ln in enumerate(lines) if PATCH_ANCHOR in ln), None)
    if anchor_idx is None:
        return "anchor_not_found"

    # Insert after the `end` that closes the `if errMsg then` block following the
    # anchor. Fall back to right after the anchor line.
    insert_at = anchor_idx + 1
    for j in range(anchor_idx + 1, min(anchor_idx + 4, len(lines))):
        if lines[j].strip() == "end":
            insert_at = j + 1
            break

    newline = "\n"
    if lines and lines[insert_at - 1].endswith("\r\n"):
        newline = "\r\n"
    lines.insert(insert_at, ADDON_LOADER_LINE + newline)
    _write_lua(launch, "".join(lines))
    return "patched"


def _backup_and_patch_launch_lua(launch: Path) -> str:
    """
    Back up Launch.lua, then patch it. Returns what _patch_launch_lua returns.

    The backup is refreshed every time the file is about to be patched: an
    unpatched Launch.lua is exactly PoB's current file, so the backup always
    matches the installed PoB version. Taking it only once (at first install)
    left a pre-update Launch.lua in the backup after every PoB update.
    """
    backup = launch.with_name(LAUNCH_BACKUP_NAME)
    if ADDON_LOADER_MARKER not in _read_lua(launch):
        shutil.copy2(launch, backup)
    return _patch_launch_lua(launch)


def _strip_loader_line(launch: Path) -> bool:
    """Remove the addon loader line from Launch.lua. Returns True if one was removed."""
    lines = _read_lua(launch).splitlines(keepends=True)
    kept = [ln for ln in lines if ADDON_LOADER_MARKER not in ln]
    if len(kept) == len(lines):
        return False
    _write_lua(launch, "".join(kept))
    return True


def install_addon(
    pob_path: Optional[Path] = None,
    source_dir: Optional[Path] = None,
    overwrite: bool = True,
) -> Dict[str, object]:
    """
    Install the MCP Bridge addon into a PoB (PoE2) installation.

    Args:
        pob_path: PoB install root. Auto-detected if omitted.
        source_dir: Addon source (folder with init.lua + MCPBridge/). Auto-located
                    from the repo/bundle if omitted.
        overwrite: Re-copy addon files even if already present.

    Returns:
        Result dict: {success, pob_path, launch_patch, message}. On failure,
        success is False and message explains why.
    """
    if pob_path is None:
        pob_path = find_pob_installation()
    if pob_path is None:
        return {
            "success": False,
            "message": "Path of Building installation not found. "
            "Set POB_PATH or pass pob_path explicitly.",
        }
    pob_path = normalize_pob_path(pob_path)
    layout = _pob_layout(pob_path)
    if layout is None:
        return {
            "success": False,
            "message": f"Not a PoB install (no Launch.lua found, checked src/ and "
            f"root layouts): {pob_path}",
        }
    if _is_poe1(pob_path):
        return {
            "success": False,
            "message": f"That is Path of Building for Path of Exile 1, nothing was changed: "
            f"{pob_path}. The addon needs Path of Building (PoE2).",
        }

    if source_dir is None:
        source_dir = _bundled_addon_source()
    if source_dir is None or not (Path(source_dir) / "init.lua").is_file():
        return {
            "success": False,
            "message": "The add-on files are missing from this server's installation. Update or "
            "reinstall the server, then try again.",
        }
    source_dir = Path(source_dir)

    addons = _addons_dir(pob_path, layout)
    try:
        # Copy init.lua + MCPBridge/ into PoB's Addons folder.
        (addons / "MCPBridge").mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_dir / "init.lua", addons / "init.lua")
        for name in ("bridge.lua", "commands.lua", "config.lua"):
            src = source_dir / "MCPBridge" / name
            if src.is_file():
                shutil.copy2(src, addons / "MCPBridge" / name)
    except OSError as e:
        return {
            "success": False,
            "message": f"Failed to copy addon files (permissions? PoB in Program "
            f"Files needs admin): {e}",
        }

    launch = _launch_lua_path(pob_path, layout)
    try:
        patch_result = _backup_and_patch_launch_lua(launch)
    except OSError as e:
        return {
            "success": False,
            "message": f"Failed to patch Launch.lua: {e}",
        }

    if patch_result == "anchor_not_found":
        return {
            "success": False,
            "pob_path": str(pob_path),
            "launch_patch": patch_result,
            "message": "Addon files copied, but could not find the Launch.lua "
            "anchor to inject the loader. PoB version may have changed; "
            "patch manually (see pob_addon/README.md).",
        }

    return {
        "success": True,
        "pob_path": str(pob_path),
        "launch_patch": patch_result,
        "message": "MCP Bridge addon installed. Restart Path of Building; it will "
        "listen on 127.0.0.1:49085.",
    }


def uninstall_addon(pob_path: Optional[Path] = None) -> Dict[str, object]:
    """
    Remove the addon files and the Launch.lua loader line, and delete the backup.
    """
    if pob_path is None:
        pob_path = find_pob_installation()
    if pob_path is None:
        return {"success": False, "message": "PoB installation not found."}
    pob_path = Path(pob_path)
    layout = _pob_layout(pob_path)

    # Remove addon files.
    addons_root = _addons_dir(pob_path, layout)
    addons = addons_root / "MCPBridge"
    removed = []
    if addons.exists():
        shutil.rmtree(addons, ignore_errors=True)
        removed.append(str(addons))
    init_lua = addons_root / "init.lua"
    if init_lua.exists():
        init_lua.unlink()
        removed.append(str(init_lua))
    if addons_root.is_dir() and not any(addons_root.iterdir()):
        addons_root.rmdir()

    # Strip only the loader line rather than restoring the backup: if PoB
    # updated since the backup was taken, restoring it would put an older
    # Launch.lua over the current one. The backup is then discarded.
    launch = _launch_lua_path(pob_path, layout)
    try:
        if launch.is_file():
            _strip_loader_line(launch)
        launch.with_name(LAUNCH_BACKUP_NAME).unlink(missing_ok=True)
    except OSError as e:
        return {
            "success": False,
            "pob_path": str(pob_path),
            "removed": removed,
            "message": f"Removed addon files, but could not clean Launch.lua: {e}. "
            f"Remove the line containing '{ADDON_LOADER_MARKER}' from {launch} by hand.",
        }

    return {
        "success": True,
        "pob_path": str(pob_path),
        "removed": removed,
        "message": "MCP Bridge addon uninstalled. Restart Path of Building.",
    }


def ensure_installed(pob_path: Optional[Path] = None) -> Dict[str, object]:
    """
    Make the addon survive PoB updates by auto-repairing it.

    PoB's auto-updater overwrites tracked source files — including
    ``src/Launch.lua`` — which silently removes our one-line loader hook. The
    ``src/Addons/`` folder is NOT in PoB's update manifest, so the addon files
    themselves survive; only the Launch.lua hook is lost. This function detects
    that state and re-applies just what's missing, so a user never has to
    manually reinstall after a PoB patch.

    Returns one of action: "ok" (nothing needed), "repatched" (Launch.lua hook
    re-applied after an update wiped it), "installed" (full install), or
    "failed".
    """
    if pob_path is None:
        pob_path = find_pob_installation()
    if pob_path is None:
        return {"action": "failed", "message": "PoB installation not found."}
    pob_path = Path(pob_path)

    state = is_addon_installed(pob_path)
    if state["installed"]:
        return {
            "action": "ok",
            "pob_path": str(pob_path),
            "message": "Addon present and Launch.lua hooked.",
        }

    # Files survived an update but the Launch.lua hook was wiped: re-patch only.
    if state["files_present"] and not state["launch_patched"]:
        launch = _launch_lua_path(pob_path)
        try:
            patch_result = _backup_and_patch_launch_lua(launch)
        except OSError as e:
            return {"action": "failed", "message": f"Re-patch failed: {e}"}
        if patch_result == "anchor_not_found":
            # PoB's Launch.lua changed shape in the update — fall back to a full
            # reinstall (re-copies addon + re-finds the anchor).
            return install_addon(pob_path)
        return {
            "action": "repatched",
            "pob_path": str(pob_path),
            "message": "PoB updated and removed the addon hook; re-applied it. "
            "Restart Path of Building.",
        }

    # Nothing (or only a partial) deployment present: do a full install.
    result = install_addon(pob_path)
    result["action"] = "installed" if result.get("success") else "failed"
    return result


def get_bridge_status(
    host: str = "127.0.0.1",
    port: int = 49085,
    pob_path: Optional[Path] = None,
    only_port: bool = False,
) -> Dict[str, object]:
    """
    One-shot status: is PoB installed, is the addon deployed, and is the live
    bridge reachable right now?

    This is the data backing the ``pob_status`` MCP tool. It never raises.
    ``only_port`` asks just the PoB on ``port`` and does not look for another one.
    """
    if pob_path is None:
        pob_path = find_pob_installation()

    result: Dict[str, object] = {
        "pob_installed": pob_path is not None,
        "pob_path": str(pob_path) if pob_path else None,
        "addon_installed": False,
        "files_present": False,
        "launch_patched": False,
        "outdated_files": [],
        "bridge_reachable": False,
        "ping": None,
    }

    if pob_path is not None:
        deploy = is_addon_installed(Path(pob_path))
        result["addon_installed"] = deploy["installed"]
        result["files_present"] = deploy["files_present"]
        try:
            result["outdated_files"] = outdated_addon_files(Path(pob_path))
        except OSError as e:
            logger.warning("Could not compare addon files: %s", e)
        result["launch_patched"] = deploy["launch_patched"]

    # Probe the live bridge regardless of detected install (user may run a
    # custom path). Import here to avoid a hard dependency cycle.
    try:
        from .client import PoBClient
    except ImportError:  # pragma: no cover - direct execution fallback
        from src.pob.client import PoBClient  # type: ignore

    result["bridge_port"] = None
    try:
        # Scan the default + fallback ports (the addon may have bound 49086-49088
        # if 49085 was busy), starting from the requested port.
        others = () if only_port else PoBClient.BRIDGE_PORTS
        scan = (port,) + tuple(p for p in others if p != port)
        client = PoBClient.find_bridge(host=host, ports=scan, timeout=2.0)
        if client is not None:
            result["bridge_reachable"] = True
            result["bridge_port"] = client.port
            result["ping"] = client.ping()
    except Exception as e:  # noqa: BLE001 - status must never raise
        result["ping_error"] = str(e)

    return result
