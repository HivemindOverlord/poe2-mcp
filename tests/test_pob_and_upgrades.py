"""
Upgrading an existing install.

Found on 2026-12-27 by upgrading a real pip install of 1.0.74: the version left
by its last data download stayed behind, so newer data that came with the
upgrade was offered an "update" that put older files over it. Before that, the
first update of a pip install said "updated" and changed nothing.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from src.data import data_distributor as dd

ITEMS = "game/base_items/base_items.json"


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A pip install (no git) whose own data is data-v1.0.1-1."""
    base = tmp_path / "install"
    (base / "data" / ITEMS).parent.mkdir(parents=True)
    (base / "data" / ITEMS).write_text("shipped", encoding="utf-8")
    _write_version(base / "data" / "game" / "version.json", "released_as", "data-v1.0.1-1")
    monkeypatch.setattr(dd, "_BASE_DIR", base)
    monkeypatch.setattr(dd, "_DATA_DIR", base / "data")
    monkeypatch.setattr(dd, "_VERSION_FILE", base / "data" / "version.json")
    monkeypatch.delenv("POE2_MCP_NO_DATA_FETCH", raising=False)
    return base


def _write_version(path: Path, key: str, tag: str) -> None:
    path.write_text(json.dumps({key: tag}), encoding="utf-8")


def _publish(monkeypatch, tmp_path: Path, tag: str) -> None:
    """Make ``tag`` the newest release."""
    zip_path = tmp_path / f"{tag}.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("version.json", json.dumps({"release_tag": tag}))
        zf.writestr(ITEMS, "from the release")
    asset = {"name": dd.BUNDLE_ASSET_NAME, "browser_download_url": zip_path.as_uri()}
    monkeypatch.setattr(dd, "get_latest_release_info", lambda: {"tag_name": tag, "assets": [asset]})


@pytest.mark.parametrize("last_download", [None, "data-v1.0.0-1", "data-v1.0.0-2"])
def test_an_older_release_never_replaces_newer_data(install, tmp_path, monkeypatch, last_download):
    if last_download:
        _write_version(install / "data" / "version.json", "release_tag", last_download)
    _publish(monkeypatch, tmp_path, "data-v1.0.0-2")

    assert dd.get_local_data_version()["release_tag"] == "data-v1.0.1-1"
    assert dd.needs_update()[0] is False
    dd.ensure_data_current(consent=True)
    assert (install / "data" / ITEMS).read_text(encoding="utf-8") == "shipped"

    # Even when the bundle is installed by hand
    dd.install_bundle(tmp_path / "data-v1.0.0-2.zip")
    assert (install / "data" / ITEMS).read_text(encoding="utf-8") == "shipped"


@pytest.mark.parametrize("last_download", [None, "data-v1.0.0-2"])
def test_a_newer_release_is_really_installed(install, tmp_path, monkeypatch, last_download):
    if last_download:
        _write_version(install / "data" / "version.json", "release_tag", last_download)
    _publish(monkeypatch, tmp_path, "data-v1.0.2-1")

    assert dd.needs_update()[0] is True
    ok, message = dd.ensure_data_current(consent=True)
    assert ok, message
    assert (install / "data" / ITEMS).read_text(encoding="utf-8") == "from the release"
    assert dd.needs_update()[0] is False


def test_a_newer_release_still_waits_for_permission(install, tmp_path, monkeypatch):
    monkeypatch.delenv("POE2_MCP_AUTO_UPDATE", raising=False)
    _publish(monkeypatch, tmp_path, "data-v1.0.2-1")
    ok, message = dd.ensure_data_current()
    assert ok and "consent" in message
    assert (install / "data" / ITEMS).read_text(encoding="utf-8") == "shipped"


@pytest.mark.parametrize("damaged", ["{", "[]", '{"released_as": 5}'])
def test_a_damaged_version_file_is_ignored(install, damaged):
    (install / "data" / "game" / "version.json").write_text(damaged, encoding="utf-8")
    assert dd.get_local_data_version() is None
    _write_version(install / "data" / "version.json", "release_tag", "data-v1.0.0-2")
    assert dd.get_local_data_version()["release_tag"] == "data-v1.0.0-2"
