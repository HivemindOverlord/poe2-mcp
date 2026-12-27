"""
check_for_updates on a pip install and on the Claude Desktop extension.

Found on 2026-12-27: with the newest version installed by pip, the tool always
answered "Update available: yes" and told the player to reinstall the .mcpb, a
file that only Claude Desktop users have.
"""

from __future__ import annotations

import io
import json
from importlib import metadata
from pathlib import Path

import pytest

from src.data import update_manager as um

PUBLISHED = "a" * 40


@pytest.fixture(autouse=True)
def not_a_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "_BASE_DIR", tmp_path)
    monkeypatch.setattr(um, "_MANIFEST_FILE", tmp_path / "mcpb_bundle" / "manifest.json")
    monkeypatch.setattr(um, "_BUILD_INFO_FILE", tmp_path / "build_info.json")
    monkeypatch.delenv("POE2_MCP_NO_CODE_CHECK", raising=False)
    monkeypatch.delenv("POE2_MCP_AUTO_UPDATE", raising=False)
    release = {"tag_name": "mcpb-latest", "body": f"Commit: {PUBLISHED}"}
    monkeypatch.setattr(um, "_latest_code_release", lambda: release)
    return tmp_path


def _pip_install(monkeypatch, version: str) -> None:
    class Package:
        def __init__(self) -> None:
            self.version = version

        def locate_file(self, path: str) -> Path:
            return Path(um.__file__).resolve().parents[2] / path

    monkeypatch.setattr(um.metadata, "distribution", lambda name: Package())


def _not_pip(monkeypatch) -> None:
    def missing(name: str):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(um.metadata, "distribution", missing)


@pytest.mark.parametrize(
    "installed, newest, expected",
    [("1.0.74", "1.0.74", False), ("1.0.9", "1.0.10", True), ("1.0.80", "1.0.74", False)],
)
def test_pip_install_is_compared_with_pypi(monkeypatch, installed, newest, expected):
    _pip_install(monkeypatch, installed)
    reply = json.dumps({"info": {"version": newest}}).encode()
    monkeypatch.setattr(um.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(reply))
    status = um.get_code_status()
    assert status["install_kind"] == "pip"
    assert (status["current"], status["latest"]) == (installed, newest)
    assert status["checked"] and status["update_available"] is expected
    assert ("pip install --upgrade poe2-mcp" in status["reason"]) is expected
    assert ".mcpb" not in um._recommend({"update_available": False}, status)


@pytest.mark.parametrize("reply", [b"not json", b"[]", b"{}"])
def test_unreadable_pypi_reply_is_not_an_update(monkeypatch, reply):
    _pip_install(monkeypatch, "1.0.74")
    monkeypatch.setattr(um.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(reply))
    status = um.get_code_status()
    assert not status["checked"] and not status["update_available"]
    assert "PyPI" in status["reason"]


def test_another_installed_copy_does_not_count(monkeypatch, tmp_path):
    """The extension can run in a Python that also has the pip package."""

    class Elsewhere:
        version = "1.0.74"

        def locate_file(self, path: str) -> Path:
            return tmp_path / path

    monkeypatch.setattr(um.metadata, "distribution", lambda name: Elsewhere())
    assert um.detect_install_kind() == "packaged"


@pytest.mark.parametrize("commit, expected", [(PUBLISHED, False), ("b" * 40, True)])
def test_extension_names_its_own_build(monkeypatch, not_a_checkout, commit, expected):
    _not_pip(monkeypatch)
    (not_a_checkout / "build_info.json").write_text(json.dumps({"commit": commit}))
    status = um.get_code_status()
    assert status["current"] == f"build ({commit[:7]})"
    assert status["checked"] and status["update_available"] is expected


def test_copy_without_a_build_number_is_not_called_outdated(monkeypatch):
    _not_pip(monkeypatch)
    status = um.get_code_status()
    assert not status["update_available"] and not status["checked"]
    assert "can't be compared" in status["reason"]
