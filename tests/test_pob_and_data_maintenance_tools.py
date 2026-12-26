"""
The maintenance tools: updates, health check, cache and error report.

Found by running them for real on 2026-12-26: installing the data bundle put
older files over newer ones that git tracks, local data newer than the release
was offered a "downgrade", clear_cache reported success with its disk cache
closed, and the error report repeated what the user had typed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import error_reporter
from src.api.cache_manager import CacheManager
from src.data import data_distributor as dd
from src.data import game_data
from src.data import update_manager as um
from src.mcp_server import PoE2BuildOptimizerMCP

UNIQUES = "game/uniques/uniques.json"


def _git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    plain = ["-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    return subprocess.run(
        ["git", "-C", str(repo), *identity, *plain, *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _bundle(path: Path, tag: str = "data-v1.0.0-2") -> Path:
    files = {UNIQUES: b'"old"', "mods_big.json": b'"mods"'}
    meta = {n: {"sha256": hashlib.sha256(b).hexdigest()} for n, b in files.items()}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("version.json", json.dumps({"release_tag": tag, "files": meta}))
        for name, body in files.items():
            zf.writestr(name, body)
    return path


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An install folder whose uniques.json is newer than the bundle's."""
    base = tmp_path / "install"
    (base / "data" / UNIQUES).parent.mkdir(parents=True)
    (base / "data" / UNIQUES).write_text('"new"', encoding="utf-8")
    monkeypatch.setattr(dd, "_BASE_DIR", base)
    monkeypatch.setattr(dd, "_DATA_DIR", base / "data")
    monkeypatch.setattr(dd, "_VERSION_FILE", base / "data" / "version.json")
    monkeypatch.setattr(um, "_BASE_DIR", base)
    monkeypatch.setattr(um, "_REPLACED_DIR", base / "cache" / "replaced_data", raising=False)
    for name in ("POE2_MCP_NO_CODE_CHECK", "POE2_MCP_AUTO_UPDATE", "POE2_MCP_NO_DATA_FETCH"):
        monkeypatch.delenv(name, raising=False)
    return base


@pytest.fixture
def checkout(install, tmp_path):
    """The same install as a git checkout, one commit behind origin/main."""
    _git(install, "init", "-q", "-b", "main")
    (install / ".gitignore").write_text("cache/\n", encoding="utf-8")
    _git(install, "add", "-A")
    _git(install, "commit", "-qm", "one")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(install), str(origin)], check=True)
    _git(install, "remote", "add", "origin", str(origin))
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    (other / "code.py").write_text("x = 1\n", encoding="utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-qm", "two")
    _git(other, "push", "-q", "origin", "main")
    return install


def _release(install_dir: Path, tmp_path: Path, tag: str = "data-v1.0.0-2") -> dict:
    zip_path = _bundle(tmp_path / f"{tag}.zip", tag)
    asset = {"name": dd.BUNDLE_ASSET_NAME, "browser_download_url": zip_path.as_uri()}
    return {"tag_name": tag, "assets": [asset]}


# --- installing data -------------------------------------------------------


@pytest.mark.parametrize("kind", ["checkout", "install"])
def test_first_data_install_keeps_newer_files(kind, request, tmp_path):
    base = request.getfixturevalue(kind)
    assert dd.download_and_install(_release(base, tmp_path))
    assert (base / "data" / UNIQUES).read_text(encoding="utf-8") == '"new"'
    assert (base / "data" / "mods_big.json").exists()
    assert dd.get_local_data_version()["release_tag"] == "data-v1.0.0-2"
    assert not list((base / "data").glob(".bundle-*"))


def test_package_upgrade_replaces_its_data(install, tmp_path):
    (install / "data" / "version.json").write_text('{"release_tag": "data-v1.0.0-1"}')
    assert dd.download_and_install(_release(install, tmp_path))
    assert (install / "data" / UNIQUES).read_text(encoding="utf-8") == '"old"'


def test_broken_download_changes_nothing(install, tmp_path):
    release = _release(install, tmp_path)
    (tmp_path / "data-v1.0.0-2.zip").write_bytes(b"not a zip")
    assert not dd.download_and_install(release)
    assert [p.name for p in (install / "data").iterdir()] == ["game"]


# --- which release is newer ------------------------------------------------


@pytest.mark.parametrize(
    "local, remote, expected",
    [
        ("data-v1.0.0-3", "data-v1.0.0-2", False),
        ("data-v1.0.0-2", "data-v1.0.0-2", False),
        ("data-v1.0.0-2", "data-v1.0.0-10", True),
        ("data-v1.9.0-1", "data-v1.10.0-1", True),
    ],
)
def test_only_a_newer_release_is_an_update(monkeypatch, local, remote, expected):
    monkeypatch.setattr(dd, "get_local_data_version", lambda: {"release_tag": local})
    monkeypatch.setattr(dd, "get_latest_release_info", lambda: {"tag_name": remote})
    assert dd.needs_update()[0] is expected


# --- code updates after a data install -------------------------------------


def test_downloaded_data_does_not_block_code_updates(checkout, tmp_path):
    assert dd.download_and_install(_release(checkout, tmp_path))
    assert um.get_code_status()["can_self_apply"] is True
    assert um.apply_code_update(consent=True)["ok"]
    assert (checkout / "code.py").exists()


def test_update_repairs_files_an_old_bundle_overwrote(checkout, tmp_path):
    with zipfile.ZipFile(_bundle(tmp_path / "b.zip")) as zf:  # what older versions did
        zf.extractall(checkout / "data")
    assert um.apply_code_update(consent=True)["ok"]
    assert (checkout / "data" / UNIQUES).read_text(encoding="utf-8") == '"new"'
    backup = checkout / "cache" / "replaced_data" / "data" / UNIQUES
    assert backup.read_text(encoding="utf-8") == '"old"'


def test_the_users_own_edits_still_block_an_update(checkout):
    (checkout / "data" / UNIQUES).write_text('"mine"', encoding="utf-8")
    assert not um.apply_code_update(consent=True)["ok"]
    assert (checkout / "data" / UNIQUES).read_text(encoding="utf-8") == '"mine"'


def test_local_commits_are_not_an_update(checkout):
    _git(checkout, "pull", "-q", "origin", "main")
    (checkout / "mine.py").write_text("", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-qm", "local")
    assert um.get_code_status()["update_available"] is False


def test_packaged_build_knows_when_it_is_current(install, monkeypatch):
    commit = "a" * 40
    (install / "build_info.json").write_text(json.dumps({"commit": commit}))
    monkeypatch.setattr(um, "_BUILD_INFO_FILE", install / "build_info.json", raising=False)
    release = {"tag_name": "mcpb-latest", "body": f"Built.\n\nCommit: {commit}"}
    monkeypatch.setattr(um, "_latest_code_release", lambda: release)
    assert um.get_code_status()["update_available"] is False
    release["body"] = "Commit: " + "b" * 40
    assert um.get_code_status()["update_available"] is True


# --- error report ----------------------------------------------------------


def _observed(message: str, arguments: dict) -> str:
    recorder = error_reporter.ErrorRecorder()
    recorder.observe("tool", arguments, [SimpleNamespace(text=message)])
    return recorder.recent()[0]["message"] if recorder.count() else ""


@pytest.mark.parametrize(
    "message, arguments",
    [
        ("Error: Unknown rarity 'MyHero'. Use: magic", {"rarity": "MyHero"}),
        ("Error: unknown types ['myhero']", {"types": ["MyHero"]}),
        ("Error: no node 'MyHero'", {"data": {"character": {"name": "MyHero"}}}),
        ("Error: bad code 'MyHero...'", {"code": "MyHero" + "x" * 500}),
        ("Error: can't open C:\\Users\\MyHero\\b.xml", {}),
        ("Error: can't open /home/MyHero/b.xml", {}),
    ],
)
def test_report_leaves_out_what_the_user_typed(message, arguments):
    captured = _observed(message, arguments)
    assert captured.startswith("Error:")
    assert "myhero" not in captured.lower()


def test_redaction_keeps_the_rest_of_the_message():
    captured = _observed("Error: Unknown rarity 'x1'. Use: magic", {"rarity": "x1"})
    assert captured == "Error: Unknown rarity '<rarity>'. Use: magic"


@pytest.mark.parametrize(
    "text, is_error",
    [
        ("PoB import failed: bad header", True),
        ("check_for_updates encountered an error: timeout", True),
        ("Error in reconcile_defensive_stats: x", True),
        ("# Error handling: a heading", False),
        ("Fireball: deals damage", False),
    ],
)
def test_every_failure_wording_is_captured(text, is_error):
    assert bool(_observed(text, {})) is is_error


# --- health check and cache ------------------------------------------------


@pytest.fixture
async def server():
    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    yield instance
    await instance.cleanup()


async def _call(instance, tool, **arguments) -> str:
    return (await instance.handle_call_tool(tool, arguments))[0].text


@pytest.mark.asyncio
async def test_health_check_reports_a_healthy_server(server):
    for verbose in (False, True):
        text = await _call(server, "health_check", verbose=verbose)
        assert "ALL SYSTEMS OPERATIONAL" in text, text
        assert "Uniques: " in text
        # Tools and characters that are no longer available.
        assert "setup_trade_auth" not in text and "DoesFireWork" not in text


def test_dataset_check_finds_missing_and_broken_files(tmp_path):
    shutil.copytree(game_data.GAME_DATA_DIR / "uniques", tmp_path / "game" / "uniques")
    (tmp_path / "psg_passive_nodes.json").write_text('{"1": {', encoding="utf-8")
    result = game_data.check_datasets(tmp_path)
    assert result["Uniques"][1] is None
    assert "missing" in result["Item modifiers"][1]
    assert "can't be read" in result["Passive tree layout"][1]


@pytest.mark.asyncio
async def test_clear_cache_reports_what_happened(server, tmp_path):
    await server.cache_manager.close()
    server.cache_manager = CacheManager()
    server.cache_manager.sqlite_path = tmp_path / "cache.db"
    await server.cache_manager.initialize()
    await server.cache_manager.set("k", 1)

    text = await _call(server, "clear_cache")
    assert "Memory: 1 item(s) removed" in text and "Disk: 1 item(s) removed" in text
    assert await server.cache_manager.get("k") is None

    await server.cache_manager.close()
    server.cache_manager.sqlite_conn = None
    text = await _call(server, "clear_cache")
    assert "Not cleared" in text and "Disk:" not in text
