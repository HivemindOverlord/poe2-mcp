"""Permissioned self-update orchestration for the PoE2 MCP server.

The server has two independently-updatable layers:

  * **Game data** — the curated `.datc64`-extracted JSON bundle distributed as
    `poe2-data.zip` via GitHub Releases (see `data_distributor`).
  * **Code** — the MCP server itself. How it updates depends on how it was
    installed: a *git checkout* fast-forwards `main`; a *packaged* install
    (the `.mcpb` Claude Desktop bundle, or pip) is replaced by reinstalling a
    newer artifact, which the running process cannot do to itself.

Consent model
=============
Updates are NEVER applied silently. A single env var sets the standing policy:

  * ``POE2_MCP_AUTO_UPDATE=1``  -> ``auto``   : permission granted ahead of time;
                                                stale data/code applied on launch.
  * (default)                   -> ``notify`` : check + report, never auto-apply.
  * ``POE2_MCP_NO_DATA_FETCH=1`` / ``POE2_MCP_NO_CODE_CHECK=1`` -> ``off`` per layer.

Interactive permission is also possible at runtime: the ``check_for_updates``
MCP tool reports status, and invoking it with ``apply=true`` IS the user's
explicit consent to apply right then.

Bootstrap exception
===================
A *fresh* install with no game data at all cannot function. Acquiring data for
the first time is treated as bootstrap (the act of installing the MCP is consent
to fetch the data it needs) and is always allowed. Only *upgrading* already-
working data to a newer release is gated behind consent.

Per CLAUDE.md data policy: the only external data source is this repo's own
GitHub Releases bundle. Code update checks hit only the GitHub API / origin.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.request
from importlib import metadata
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # package import (normal runtime)
    from . import data_distributor as _dd
except ImportError:  # direct-execution fallback
    import data_distributor as _dd  # type: ignore

logger = logging.getLogger(__name__)

GITHUB_REPO = _dd.GITHUB_REPO
PACKAGE = "poe2-mcp"  # name on PyPI
PYPI_API = f"https://pypi.org/pypi/{PACKAGE}/json"
RELEASES_API = _dd.RELEASES_API

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
_MANIFEST_FILE = _BASE_DIR / "mcpb_bundle" / "manifest.json"
# Written into the .mcpb by scripts/build_mcpb_bundle.py.
_BUILD_INFO_FILE = _BASE_DIR / "build_info.json"
# Copies of data files put back by restore_bundle_overwrites().
_REPLACED_DIR = _BASE_DIR / "cache" / "replaced_data"


# ---------------------------------------------------------------------------
# Consent policy
# ---------------------------------------------------------------------------
def consent_mode(layer: str) -> str:
    """Return the standing consent policy for ``layer`` ('data' or 'code').

    One of: ``'off'`` (don't even check), ``'auto'`` (apply without asking),
    ``'notify'`` (check + report, the default). Derived purely from env so the
    policy is identical whether read at launch or inside an MCP handler.
    """
    if layer == "data" and os.environ.get("POE2_MCP_NO_DATA_FETCH"):
        return "off"
    if layer == "code" and os.environ.get("POE2_MCP_NO_CODE_CHECK") == "1":
        return "off"
    if os.environ.get("POE2_MCP_AUTO_UPDATE") == "1":
        return "auto"
    return "notify"


# ---------------------------------------------------------------------------
# Install-kind detection
# ---------------------------------------------------------------------------
def _git(*args: str, timeout: int = 10) -> Optional[str]:
    """Run a git command at the repo root; return stripped stdout or None."""
    git = shutil.which("git")
    if not git:
        return None
    try:
        out = subprocess.run(
            [git, "-C", str(_BASE_DIR), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
        return out.stdout.strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return None


def detect_install_kind() -> str:
    """Classify how this server was installed: 'git', 'pip' or 'packaged'.

    A git checkout has a working `.git` and resolves a toplevel. The others (a
    pip install, the .mcpb bundle, a container) can detect newer versions but
    must be replaced externally, not self-modified.
    """
    if (_BASE_DIR / ".git").exists() and _git("rev-parse", "--show-toplevel"):
        return "git"
    if _pip_version():
        return "pip"
    return "packaged"  # default: assume we can't self-modify code


def _pip_version() -> Optional[str]:
    """Version of the installed pip package, if this code runs from it."""
    try:
        package = metadata.distribution(PACKAGE)
        own_file = Path(str(package.locate_file("src/data/update_manager.py")))
        return package.version if own_file.resolve() == Path(__file__).resolve() else None
    except (metadata.PackageNotFoundError, OSError):
        return None


def uncommitted_changes() -> List[str]:
    """Tracked files with local changes.

    Untracked files don't count: the downloaded game data is untracked, and a
    fast-forward refuses to overwrite an untracked file anyway.
    """
    out = _git("diff", "--name-only", "HEAD")
    return out.splitlines() if out else []


def bundle_overwrites() -> List[str]:
    """Changed tracked files that hold exactly what the data bundle contained.

    Earlier versions unpacked the bundle over files that git tracks, which
    brought back older data and blocked every later code update.
    """
    files = (_dd.get_local_data_version() or {}).get("files") or {}
    found = []
    for path in uncommitted_changes():
        expected = (files.get(path[len("data/") :]) or {}).get("sha256")
        if not path.startswith("data/") or not expected:
            continue
        try:
            actual = hashlib.sha256((_BASE_DIR / path).read_bytes()).hexdigest()
        except OSError:
            continue
        if actual == expected:
            found.append(path)
    return found


def repair_damaged_data(files: List[str]) -> Dict[str, Any]:
    """Put back damaged or missing files (paths under data/) from git; keep a backup.

    A packaged install has no second copy of its files, so it must be reinstalled.
    """
    if detect_install_kind() != "git":
        return {"ok": False, "message": "this install cannot repair itself; reinstall the server"}
    repaired = _put_back([f"data/{name}" for name in files])
    failed = sorted({f"data/{name}" for name in files} - set(repaired))
    if failed:
        return {"ok": False, "message": f"git could not put back {', '.join(failed)}"}
    return {
        "ok": True,
        "message": f"repaired {', '.join(repaired)}; damaged copies are in {_REPLACED_DIR}",
    }


def restore_bundle_overwrites() -> List[str]:
    """Put back git's copy of files the data bundle overwrote; keep a backup."""
    return _put_back(bundle_overwrites())


def _put_back(paths: List[str]) -> List[str]:
    """Check out git's copy of each path after backing up the file that is there."""
    restored = []
    for path in paths:
        backup = _REPLACED_DIR / path
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            if (_BASE_DIR / path).exists():
                shutil.copy2(_BASE_DIR / path, backup)
        except OSError as e:
            logger.warning("Could not back up %s, leaving it alone: %s", path, e)
            continue
        if _git("checkout", "HEAD", "--", path) is not None:
            restored.append(path)
    return restored


def _build_commit() -> Optional[str]:
    """Commit this packaged build was made from, if it was recorded."""
    try:
        return json.loads(_BUILD_INFO_FILE.read_text(encoding="utf-8")).get("commit")
    except (OSError, json.JSONDecodeError):
        return None


def _packaged_code_version() -> Optional[str]:
    """Best-effort current code version for a packaged install (manifest)."""
    if _MANIFEST_FILE.exists():
        try:
            return json.loads(_MANIFEST_FILE.read_text(encoding="utf-8")).get("version")
        except (OSError, json.JSONDecodeError):
            return None
    return None


def _latest_pip_version() -> Optional[str]:
    """Newest version on PyPI, or None if it can't be read."""
    try:
        request = urllib.request.Request(
            PYPI_API, headers={"User-Agent": "poe2-mcp-update-manager"}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())["info"]["version"]
    except (OSError, ValueError, KeyError, TypeError) as e:  # offline is non-fatal
        logger.warning("Failed to query PyPI: %s", e)
        return None


def _version_order(version: str) -> List[int]:
    """Sort key of a version such as 1.0.74."""
    return [int(number) for number in re.findall(r"\d+", version)]


def _check_pip(status: Dict[str, Any], allow_network: bool) -> Dict[str, Any]:
    """Compare the installed pip package with PyPI."""
    status["current"] = _pip_version()
    if not allow_network:
        status["reason"] = "network off; cannot check for a newer version"
        return status
    status["latest"] = _latest_pip_version()
    if not status["latest"]:
        status["reason"] = "could not get the newest version from PyPI (offline?)"
        return status
    status["checked"] = True
    if _version_order(status["latest"]) > _version_order(status["current"] or ""):
        status["update_available"] = True
        status["reason"] = (
            f"version {status['latest']} is out; run `pip install --upgrade {PACKAGE}` "
            "in the Python this server uses, then restart it"
        )
    else:
        status["reason"] = "this is the newest version"
    return status


def _latest_code_release() -> Optional[Dict[str, Any]]:
    """Newest GitHub release that is NOT a `data-*` bundle (i.e. a code build).

    Includes prereleases (the rolling `mcpb-latest` build) so packaged users
    learn when a fresher Desktop bundle is available. Returns the raw release
    dict or None.
    """
    try:
        req = urllib.request.Request(
            RELEASES_API,
            headers={
                "User-Agent": "poe2-mcp-update-manager",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            releases = json.loads(r.read())
    except Exception as e:  # network failure is non-fatal
        logger.warning("Failed to query GitHub Releases for code version: %s", e)
        return None
    for rel in releases:
        if rel.get("draft"):
            continue
        if not str(rel.get("tag_name", "")).startswith("data-"):
            return rel
    return None


# ---------------------------------------------------------------------------
# Status aggregation
# ---------------------------------------------------------------------------
def get_data_status(allow_network: bool = True) -> Dict[str, Any]:
    """Summarize game-data freshness using data_distributor."""
    local = _dd.get_local_data_version()
    local_tag = (local or {}).get("release_tag")
    status: Dict[str, Any] = {
        "layer": "data",
        "consent_mode": consent_mode("data"),
        "local_tag": local_tag,
        "is_bootstrap": local is None,
        "latest_tag": None,
        "checked": False,  # True once compared with the newest release
        "update_available": False,
        "reason": "",
    }
    if not allow_network or status["consent_mode"] == "off":
        status["reason"] = "freshness check skipped (network off or POE2_MCP_NO_DATA_FETCH)"
        return status
    remote = _dd.get_latest_release_info()
    if not remote:
        status["reason"] = "could not get the release list from GitHub (offline?)"
        return status
    status["checked"] = True
    status["latest_tag"] = remote.get("tag_name")
    update, reason = _dd.needs_update()
    status["update_available"] = update
    status["reason"] = reason
    return status


def get_code_status(allow_network: bool = True) -> Dict[str, Any]:
    """Summarize code freshness, branching on install kind."""
    kind = detect_install_kind()
    status: Dict[str, Any] = {
        "layer": "code",
        "install_kind": kind,
        "consent_mode": consent_mode("code"),
        "checked": False,  # True once compared with the newest code
        "update_available": False,
        "can_self_apply": kind == "git",
        "current": None,
        "latest": None,
        "reason": "",
    }
    if status["consent_mode"] == "off":
        status["reason"] = "code check disabled (POE2_MCP_NO_CODE_CHECK=1)"
        return status

    if kind == "git":
        branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        status["current"] = _git("rev-parse", "--short", "HEAD")
        if branch != "main":
            status["reason"] = f"on branch '{branch}' (not main); not tracking updates"
            status["can_self_apply"] = False
            return status
        if not allow_network:
            status["reason"] = "network off; cannot compare to origin/main"
            return status
        if _git("fetch", "--quiet", "origin", "main", timeout=30) is None:
            status["reason"] = "could not fetch origin (offline?)"
            return status
        status["checked"] = True
        remote_head = _git("rev-parse", "origin/main")
        local_head = _git("rev-parse", "HEAD")
        if remote_head and local_head and remote_head != local_head:
            behind = _git("rev-list", "--count", f"{local_head}..{remote_head}") or "?"
            if behind == "0":
                status["reason"] = "ahead of origin/main; nothing to update"
                return status
            overwritten = bundle_overwrites()
            own_changes = [p for p in uncommitted_changes() if p not in overwritten]
            dirty = bool(own_changes)
            status["update_available"] = True
            status["latest"] = remote_head[:7] if remote_head else None
            status["can_self_apply"] = not dirty
            status["reason"] = f"{behind} commit(s) behind origin/main" + (
                "; working tree dirty (manual pull needed)" if dirty else ""
            )
            if overwritten:
                status["reason"] += (
                    f"; {len(overwritten)} data file(s) were overwritten by an older data "
                    "bundle and are put back when you apply the update"
                )
        else:
            status["reason"] = "up to date with origin/main"
        return status

    if kind == "pip":
        return _check_pip(status, allow_network)

    # packaged (.mcpb): can detect, cannot self-replace
    mine = _build_commit()
    status["current"] = _packaged_code_version()
    if mine:
        status["current"] = f"{status['current'] or 'build'} ({mine[:7]})"
    if not allow_network:
        status["reason"] = "network off; cannot check for newer build"
        return status
    rel = _latest_code_release()
    if rel:
        status["latest"] = rel.get("tag_name")
        if not mine:
            status["reason"] = (
                "this copy doesn't record which build it is, so it can't be compared with "
                f"the latest published build '{rel.get('tag_name')}'"
            )
            return status
        status["checked"] = True
        # Packaged installs can't reliably semver-compare a rolling tag, so we
        # only flag availability; the user decides whether to reinstall.
        published = re.search(r"Commit: ([0-9a-f]{40})", rel.get("body") or "")
        if published and mine == published[1]:
            status["reason"] = "this is the latest published build"
            return status
        status["update_available"] = True
        status["reason"] = (
            f"latest published build is '{rel.get('tag_name')}' — reinstall the "
            f".mcpb to update (a running packaged server can't replace itself)"
        )
    else:
        status["reason"] = "could not get the release list from GitHub (offline?)"
    return status


def get_update_status(allow_network: bool = True) -> Dict[str, Any]:
    """Full update picture across both layers, plus a recommended action."""
    data = get_data_status(allow_network)
    code = get_code_status(allow_network)
    any_update = bool(data["update_available"] or code["update_available"])
    return {
        "update_available": any_update,
        "checked": data["checked"] and code["checked"],
        "data": data,
        "code": code,
        "recommended_action": _recommend(data, code),
    }


def _recommend(data: Dict[str, Any], code: Dict[str, Any]) -> str:
    """Human-readable next step given the two layer statuses."""
    parts: List[str] = []
    if data["update_available"]:
        if data["is_bootstrap"]:
            parts.append("game data missing — will bootstrap on launch")
        elif data["consent_mode"] == "auto":
            parts.append(f"data update {data['latest_tag']} will apply automatically")
        else:
            parts.append(
                f"data update {data['latest_tag']} available — call check_for_updates "
                f"with apply=true, or set POE2_MCP_AUTO_UPDATE=1"
            )
    if code["update_available"]:
        if code["install_kind"] == "git" and code["can_self_apply"]:
            if code["consent_mode"] == "auto":
                parts.append("code will fast-forward on next launch")
            else:
                parts.append(
                    "code update available — call check_for_updates with apply=true, "
                    "or set POE2_MCP_AUTO_UPDATE=1 to auto fast-forward"
                )
        elif code["install_kind"] == "git":
            parts.append("code behind but working tree dirty — `git pull` manually")
        elif code["install_kind"] == "pip":
            parts.append(code["reason"])
        else:
            parts.append(f"newer build '{code['latest']}' — reinstall the .mcpb to update")
    unchecked = [
        name
        for name, status in (("game data", data), ("server code", code))
        if not status.get("checked", True)
    ]
    if unchecked:
        parts.append(f"not checked: {' and '.join(unchecked)} (reason under Status)")
    if not parts:
        return "Everything is current."
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Application (only with consent)
# ---------------------------------------------------------------------------
def _ensure_data(consent: bool) -> Dict[str, Any]:
    """Apply a pending data update if consented (bootstrap always proceeds)."""
    ok, msg = _dd.ensure_data_current(consent=consent)
    return {"ok": ok, "message": msg}


def apply_code_update(consent: bool) -> Dict[str, Any]:
    """Fast-forward the git checkout to origin/main if consented and safe.

    Packaged installs return guidance (a running bundle cannot replace itself).
    """
    code = get_code_status(allow_network=True)
    if not code["update_available"]:
        return {"ok": True, "message": code["reason"]}
    if code["install_kind"] != "git":
        return {"ok": False, "message": code["reason"]}
    if not consent:
        return {"ok": False, "message": "code update available but consent not given"}
    if not code["can_self_apply"]:
        return {"ok": False, "message": code["reason"]}
    restored = restore_bundle_overwrites()
    note = f"; put back {len(restored)} data file(s), old copies in {_REPLACED_DIR}"
    note = note if restored else ""
    if _git("merge", "--ff-only", "origin/main", timeout=30) is None:
        return {"ok": False, "message": f"fast-forward failed; pull manually{note}"}
    return {"ok": True, "message": f"fast-forwarded to {code['latest']}{note}"}


def apply_updates(consent: bool, data: bool = True, code: bool = True) -> Dict[str, Any]:
    """Apply pending updates across requested layers. Consent is mandatory.

    Returns a dict with per-layer results. ``consent`` False is honored for the
    *upgrade* path; data bootstrap (no local data) still proceeds since the MCP
    is non-functional without it.
    """
    results: Dict[str, Any] = {"data": None, "code": None}
    if data:
        results["data"] = _ensure_data(consent)
    if code:
        results["code"] = apply_code_update(consent)
    results["ok"] = all(
        (r is None) or r.get("ok", False) for r in (results["data"], results["code"])
    )
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    print(json.dumps(get_update_status(), indent=2))
