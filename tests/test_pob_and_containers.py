"""
Docker setups beyond `docker run -i --rm`, tried for the first time on 2026-12-27.

With the player's own folder as the data folder the server crashed at the start, and in a
container several replies gave advice that can't work there. scripts/docker_usage_test.py
runs the real image in CI; this covers the parts that need no Docker.
"""

from __future__ import annotations

import json

import pytest

from src import answers_in_docker as container
from src.data import fresh_data_provider as provider_module
from src.data.fresh_data_provider import FreshDataProvider
from src.data.image_data import fill


@pytest.fixture
def inside(monkeypatch):
    monkeypatch.setenv("POE2_MCP_CONTAINER", "1")


@pytest.mark.parametrize(
    "tool, arguments, reply, expected",
    [
        (
            "import_pob",
            {"pob_file_path": "C:\\Builds\\My Build.xml"},
            "PoB import failed: file not found: C:\\Builds\\My Build.xml",
            "/files/My Build.xml",
        ),
        ("pob_get_calcs", {}, "Path of Building does not answer on port 49085", "import_pob"),
        ("pob_status", {}, "PoB installed: False", "import_pob"),
        ("get_live_game_state", {}, "**Client.txt not found.**", "/files/Client.txt"),
        ("report_error", {}, "1. **Saved locally:** `/app/logs/x.json`", "is gone"),
    ],
)
def test_advice_fits_a_container(inside, tool, arguments, reply, expected):
    text = container.add_note(tool, arguments, reply)
    assert text.startswith(reply) and expected in text.split("Running in a container:")[1]


def test_login_advice_replaces_the_browser_install(inside):
    text = container.add_note("setup_trade_auth", {}, "pip install playwright")
    assert "POESESSID" in text and "pip install" not in text


@pytest.mark.parametrize(
    "tool, reply",
    [
        ("pob_get_calcs", "PoB calculation output"),
        ("import_pob", "Successfully imported build"),
        ("inspect_unique", "# Unique Not Found"),
        ("get_live_game_state", "# Live Game State"),
    ],
)
def test_other_replies_stay_as_they_are(inside, tool, reply):
    assert container.add_note(tool, {}, reply) == reply


def test_nothing_changes_outside_a_container(monkeypatch):
    monkeypatch.setattr(container, "in_container", lambda: False)
    for tool in ("setup_trade_auth", "pob_status", "report_error"):
        assert container.add_note(tool, {}, "PoB installed: False") == "PoB installed: False"


def test_a_data_folder_that_cannot_be_filled_is_explained(inside, tmp_path, monkeypatch):
    monkeypatch.setattr(container, "BASE_DIR", tmp_path)
    monkeypatch.setattr(container, "can_write", lambda folder: False)
    assert "named volume" in container.add_note("health_check", {}, "# Health")
    (tmp_path / "data" / "game").mkdir(parents=True)
    assert container.data_note() is None


def _provider(monkeypatch, folder):
    monkeypatch.setattr(provider_module, "CACHE_PATH", folder)
    provider = object.__new__(FreshDataProvider)
    provider._passive_skills = {}
    return provider


def test_a_write_protected_data_folder_does_not_stop_the_server(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("in the way")
    provider = _provider(monkeypatch, tmp_path / "file" / "fresh_gamedata")
    provider._passive_skills = {1: {"id": "a"}}
    provider._save_to_cache()


def test_an_empty_result_is_not_kept(tmp_path, monkeypatch):
    """It would be read back instead of the real data."""
    provider = _provider(monkeypatch, tmp_path / "cache")
    provider._save_to_cache()
    assert not (tmp_path / "cache").exists()
    provider._passive_skills = {1: {"id": "a"}}
    provider._save_to_cache()
    saved = tmp_path / "cache" / "passive_skills.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == [{"id": "a"}]


def _data(folder, release, **files):
    (folder / "game").mkdir(parents=True)
    version = json.dumps({"released_as": release})
    (folder / "game" / "version.json").write_text(version, encoding="utf-8")
    for name, text in files.items():
        (folder / "game" / f"{name}.json").write_text(text, encoding="utf-8")
    return folder


def _read(folder, name):
    return (folder / "game" / f"{name}.json").read_text(encoding="utf-8")


def test_an_empty_folder_gets_everything(tmp_path):
    image = _data(tmp_path / "image", "data-v1.0.0-1", gems="new", mods="new")
    assert fill(image, tmp_path / "data") == 3
    assert _read(tmp_path / "data", "gems") == "new"
    assert fill(image, tmp_path / "data") == 0


@pytest.mark.parametrize(
    "in_folder, gems",
    [("data-v1.0.0-1", "new"), ("data-v1.0.1-1", "old"), ("data-v1.0.2-1", "old")],
)
def test_an_older_volume_is_updated_and_a_newer_one_only_completed(tmp_path, in_folder, gems):
    image = _data(tmp_path / "image", "data-v1.0.1-1", gems="new", mods="new")
    data = _data(tmp_path / "data", in_folder, gems="old")
    (data / "poe2.db").write_text("the player's", encoding="utf-8")
    fill(image, data)
    assert _read(data, "gems") == gems and _read(data, "mods") == "new"
    assert (data / "poe2.db").read_text(encoding="utf-8") == "the player's"


def test_own_extracted_files_are_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2_MCP_NO_DATA_FETCH", "1")
    image = _data(tmp_path / "image", "data-v1.0.1-1", gems="new")
    data = _data(tmp_path / "data", "data-v1.0.0-1", gems="own")
    fill(image, data)
    assert _read(data, "gems") == "own"


def test_no_image_copy_or_no_write_access_is_fine(tmp_path):
    assert fill(tmp_path / "missing", tmp_path / "data") == 0
    image = _data(tmp_path / "image", "data-v1.0.0-1")
    (tmp_path / "file").write_text("in the way")
    assert fill(image, tmp_path / "file") == 0
