"""
Centralized game-data distributor.

Pulls authoritative `.datc64`-extracted game data from this repo's GitHub
Releases assets, replacing the user-extracts-from-Steam workflow. Resolves #53.

Data lifecycle
==============
1. HivemindMinion runs scripts/extract_poe2_data.py + sub-extractors after each
   patch on the maintainer's licensed PoE2 install.
2. `scripts/publish_data_release.py` bundles the canonical files into
   `poe2-data.zip` and attaches it to a GitHub Release tag like
   `data-v0.5.0-1` (patch.minor + bundle revision).
3. This module checks the local `data/version.json` against the latest release
   on startup / on demand, and downloads the bundle if newer.
4. Users may override with their own freshly-extracted data by setting
   `POE2_MCP_NO_DATA_FETCH=1` and dropping files into `data/` themselves.

Per the data policy in CLAUDE.md, this is the ONLY allowed external source
for PoE2 game-mechanics data. NEVER pull game data from third-party wikis
or APIs. The data published here is extracted exclusively from the
maintainer's licensed PoE2 install via the in-repo extraction scripts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from ..writable_paths import can_write
except ImportError:  # direct execution
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src.writable_paths import can_write

logger = logging.getLogger(__name__)

GITHUB_REPO = "HivemindOverlord/poe2-mcp"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
LATEST_RELEASE_API = f"{RELEASES_API}/latest"
BUNDLE_ASSET_NAME = "poe2-data.zip"

_BASE_DIR = Path(__file__).resolve().parent.parent.parent
_DATA_DIR = _BASE_DIR / "data"
_VERSION_FILE = _DATA_DIR / "version.json"


def release_order(tag: Optional[str]) -> Optional[Tuple[Tuple[int, ...], int]]:
    """Sort key for a tag like ``data-v1.0.0-2``; None if it has another shape."""
    match = re.fullmatch(r"data-v(\d+(?:\.\d+)*)-(\d+)", str(tag or ""))
    if not match:
        return None
    return tuple(int(n) for n in match[1].split(".")), int(match[2])


def git_tracked_data_files() -> Optional[Set[str]]:
    """Paths under data/ that git tracks, or None when this isn't a git checkout."""
    git = shutil.which("git")
    if not git or not (_BASE_DIR / ".git").exists():
        return None
    try:
        out = subprocess.run(
            [git, "-C", str(_BASE_DIR), "ls-files", "-z", "data/"],
            capture_output=True,
            timeout=15,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    names = out.stdout.decode("utf-8", "replace").split("\0")
    return {n[len("data/") :] for n in names if n}


def _read_version(path: Path) -> Optional[Dict[str, Any]]:
    """Contents of a version file, or None if it is missing or unreadable."""
    if not path.exists():
        return None
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("Failed to read %s: %s", path, e)
        return None
    return content if isinstance(content, dict) else None


def get_local_data_version() -> Optional[Dict[str, Any]]:
    """Describe the installed game data; ``release_tag`` says which release it is.

    Two files name a version: data/version.json is written by the last download,
    data/game/version.json comes with the code. A reinstall or git pull brings
    newer data but leaves the download's file behind, so the newer tag counts.

    Returns None if neither file can be read.
    """
    downloaded = _read_version(_VERSION_FILE)
    shipped_tag = (_read_version(_DATA_DIR / "game" / "version.json") or {}).get("released_as")
    shipped = release_order(shipped_tag)
    if shipped is None:
        return downloaded
    order = release_order((downloaded or {}).get("release_tag"))
    if order is not None and order >= shipped:
        return downloaded
    return {**(downloaded or {}), "release_tag": shipped_tag}


def get_latest_release_info() -> Optional[Dict[str, Any]]:
    """Query the GitHub Releases API for the latest data-bundle release.

    Filters for releases tagged `data-*` so non-data releases (eg. code-only
    `v1.0.1`) aren't mistaken for data bundles.
    """
    try:
        req = urllib.request.Request(
            RELEASES_API,
            headers={
                "User-Agent": "poe2-mcp-data-distributor",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            releases = json.loads(r.read())
    except Exception as e:
        logger.warning("Failed to query GitHub Releases: %s", e)
        return None

    bundles = [
        rel
        for rel in releases
        if not rel.get("draft")
        and not rel.get("prerelease")
        and rel.get("tag_name", "").startswith("data-")
    ]
    if bundles:
        # The API orders by commit date, so pick by version number.
        return max(bundles, key=lambda rel: release_order(rel["tag_name"]) or ((), 0))
    logger.info("No `data-*` releases found yet on %s", GITHUB_REPO)
    return None


def find_bundle_asset(release: Dict[str, Any]) -> Optional[str]:
    """Return the download URL for the data bundle asset in a release."""
    for asset in release.get("assets", []):
        if asset.get("name") == BUNDLE_ASSET_NAME:
            return asset.get("browser_download_url")
    return None


def needs_update() -> Tuple[bool, str]:
    """Check whether local data is older than the latest release.

    Returns (needs_update: bool, reason: str). The reason is suitable for
    logging or for inclusion in a `health_check` MCP tool response.
    """
    local = get_local_data_version()
    remote = get_latest_release_info()

    if not local and remote:
        return (
            True,
            f"no local data/version.json (fresh install) — latest is {remote.get('tag_name')}",
        )
    if not local and not remote:
        return (
            False,
            "could not get the release list from GitHub (offline?) — using the data that is here",
        )
    if local and not remote:
        return (
            False,
            f"keeping local data {local.get('release_tag', '?')!r}: could not get the release list "
            "from GitHub (offline?)",
        )

    local_tag = local.get("release_tag")
    remote_tag = remote.get("tag_name")
    if not local_tag or not remote_tag:
        return False, "incomplete version info; keeping local data"

    local_order, remote_order = release_order(local_tag), release_order(remote_tag)
    if local_order and remote_order and local_order > remote_order:
        return False, f"local data {local_tag!r} is newer than the latest release {remote_tag!r}"
    if local_tag != remote_tag:
        return (
            True,
            f"local data {local_tag!r} != latest released {remote_tag!r}",
        )
    return False, f"data {local_tag!r} is current"


def install_bundle(zip_path: Path) -> Tuple[int, List[str]]:
    """Unpack a data bundle into data/ without undoing newer files.

    Some files are both in the bundle and in git. Those came with the code and
    are often newer than the bundle, so they are kept:

      * git checkout: every tracked file that exists (git updates those)
      * package or container: every file already there, unless the bundle is a
        newer release than the installed data; then everything is replaced

    New files are unpacked next to data/ first, and version.json goes last, so a failed
    install leaves the old data in place and is tried again.

    Returns (number of files written, files kept).
    """
    if not can_write(_DATA_DIR):  # tempfile below would retry for hours on Windows
        raise PermissionError(f"cannot write to {_DATA_DIR}")
    tracked = git_tracked_data_files()
    installed = release_order((get_local_data_version() or {}).get("release_tag"))
    kept: List[str] = []
    written = 0
    with tempfile.TemporaryDirectory(dir=_DATA_DIR, prefix=".bundle-") as staging:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(staging)
        bundle = release_order(
            (_read_version(Path(staging) / "version.json") or {}).get("release_tag")
        )
        if installed and bundle:
            keep_existing = bundle <= installed
        else:
            keep_existing = not _VERSION_FILE.exists()
        files = sorted(
            (p for p in Path(staging).rglob("*") if p.is_file()),
            key=lambda p: p.name == "version.json" and p.parent == Path(staging),
        )
        for source in files:
            rel = source.relative_to(staging).as_posix()
            target = _DATA_DIR / rel
            keep = rel in tracked if tracked is not None else keep_existing
            if keep and target.exists():
                kept.append(rel)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)
            written += 1
    if kept:
        logger.info("Kept %d data file(s) that came with the code: %s", len(kept), kept)
    return written, kept


def download_and_install(release: Dict[str, Any]) -> bool:
    """Download the bundle asset for `release` and unzip it into data/.

    Returns True on success, False if the bundle asset is missing or the
    download/unzip failed.
    """
    url = find_bundle_asset(release)
    tag = release.get("tag_name", "unknown")
    if not url:
        logger.error("Release %s has no %s asset", tag, BUNDLE_ASSET_NAME)
        return False

    if not can_write(_DATA_DIR):
        logger.error("Cannot write to %s; bundle %s was not downloaded", _DATA_DIR, tag)
        return False

    # Close mkstemp's handle at once: Windows cannot delete an open file, so the
    # cleanup below raised WinError 32 after a successful install (#269).
    fd, tmp_name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        logger.info("Downloading data bundle %s from %s", tag, url)
        urllib.request.urlretrieve(url, tmp_path)
        size_mb = tmp_path.stat().st_size / (1024 * 1024)
        logger.info("Downloaded %.1f MB; extracting to %s", size_mb, _DATA_DIR)
        install_bundle(tmp_path)
        logger.info("Data bundle %s installed successfully", tag)
        return True
    except Exception as e:
        logger.error("Failed to install bundle %s: %s", tag, e)
        return False
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError as e:
            # A virus scanner can briefly hold the zip open. A leftover temp
            # file must not turn a finished install into a crash.
            logger.warning("Could not delete temp file %s: %s", tmp_path, e)


def ensure_data_current(
    allow_network: bool = True, consent: Optional[bool] = None
) -> Tuple[bool, str]:
    """Top-level entry: check freshness, download if needed.

    Returns (success: bool, status_msg: str). `success=True` means data is
    usable — either current, freshly updated, or stale-but-runnable (an upgrade
    was available but not applied without consent). `success=False` means a
    *required* fetch failed (offline bootstrap, no bundle, etc.).

    Consent model (honors "update only with the user's permission"):
      * `consent=None`  -> derive from env: `POE2_MCP_AUTO_UPDATE=1` grants it.
      * `consent=True`  -> apply a pending upgrade now (explicit permission).
      * `consent=False` -> upgrade detected but NOT applied; keep local data.

    Bootstrap exception: if there is NO local data at all, the fetch always
    proceeds regardless of consent — the MCP cannot function without data and
    installing it is consent to acquire what it needs.

    Honors `POE2_MCP_NO_DATA_FETCH=1` to skip the check entirely (for users
    running their own local extraction).
    """
    if os.environ.get("POE2_MCP_NO_DATA_FETCH"):
        return True, "POE2_MCP_NO_DATA_FETCH set; using local data without freshness check"
    if not allow_network:
        return True, "network disabled; using local data without freshness check"

    if consent is None:
        consent = os.environ.get("POE2_MCP_AUTO_UPDATE") == "1"

    update, reason = needs_update()
    if not update:
        return True, reason
    if not can_write(_DATA_DIR):
        return not consent, (
            f"{reason}, but {_DATA_DIR} is write-protected — using the data that came with the "
            "server. To update, reinstall it or give this user write access to that folder"
        )

    # Distinguish a first-time bootstrap (no local data) from upgrading existing
    # data. Bootstrap is always allowed; upgrades require consent.
    is_bootstrap = get_local_data_version() is None
    if not is_bootstrap and not consent:
        return True, (
            f"data update available ({reason}) — not applied without consent; "
            f"set POE2_MCP_AUTO_UPDATE=1 or use check_for_updates(apply=true). "
            f"Continuing with local data."
        )

    release = get_latest_release_info()
    if not release:
        ok_without = not is_bootstrap
        return ok_without, f"update needed ({reason}) but releases API unreachable"

    ok = download_and_install(release)
    if ok:
        return True, f"updated to {release.get('tag_name')}"
    # Bootstrap failure is fatal-ish (no data); upgrade failure leaves usable data.
    return (not is_bootstrap), f"update needed ({reason}) but download/install failed"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if len(sys.argv) == 3 and sys.argv[1] == "--install-zip":
        count, kept_files = install_bundle(Path(sys.argv[2]))
        print(f"[OK] installed {count} file(s), kept {len(kept_files)}: {kept_files}")
    else:
        ok, msg = ensure_data_current()
        print(f"[{'OK' if ok else 'FAIL'}] {msg}")
