"""
Damaged game-data files: every answer says so, and check_for_updates repairs them.

Measured by cutting each data file in half: most tools gave a normal-looking wrong answer
("0 keystones", "No unique matching 'Tabula Rasa'", other DPS numbers).
"""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from src.data import data_health, update_manager
from src.data.data_health import RUNTIME_FILES, DataHealth
from src.mcp_server import PoE2BuildOptimizerMCP

ROOT = Path(__file__).resolve().parents[1]
TREE = "psg_passive_nodes.json"


@pytest.fixture
def folder(tmp_path):
    """A small, healthy data folder."""
    data = tmp_path / "data"
    for name in RUNTIME_FILES:
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_text(json.dumps({"rows": list(range(50))}), encoding="utf-8")
    return data


def test_the_shipped_data_is_healthy():
    assert DataHealth().problems() == {}


def test_every_checked_file_comes_with_the_code():
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "data"], capture_output=True, text=True, check=True
    )
    assert {f"data/{name}" for name in RUNTIME_FILES} <= set(out.stdout.splitlines())


@pytest.mark.parametrize(
    "content, problem",
    [
        (b'{"rows": [1, 2', "is damaged or cut off"),
        (b"", "is empty"),
        (b"<html>504 Gateway Timeout</html>", "is damaged or cut off"),
        (b'{"name": "\xff\xfe"}', "is damaged or cut off"),
        (b"{}", "has no content"),
        (None, "is missing"),
    ],
)
def test_kinds_of_damage(folder, content, problem):
    file = folder / TREE
    file.unlink() if content is None else file.write_bytes(content)
    health = DataHealth(folder)
    assert health.problems() == {TREE: problem}
    assert f"data/{TREE} (passive tree nodes) {problem}" in health.warning()


def test_a_file_is_read_again_only_when_it_changes(folder, monkeypatch):
    reads = []
    real = DataHealth._read
    monkeypatch.setattr(
        DataHealth, "_read", staticmethod(lambda path: reads.append(path.name) or real(path))
    )
    health = DataHealth(folder)
    assert health.warning() is None and health.warning() is None
    assert len(reads) == len(RUNTIME_FILES)
    (folder / TREE).write_text('{"rows": [', encoding="utf-8")
    assert "damaged" in health.warning()
    assert reads[len(RUNTIME_FILES) :] == [TREE]


def test_a_repaired_file_asks_for_a_restart(folder):
    good = (folder / TREE).read_bytes()
    (folder / TREE).write_bytes(good[:20])
    health = DataHealth(folder)
    assert "is damaged" in health.warning()
    (folder / TREE).write_bytes(good)
    assert "Restart the MCP server" in health.warning() and TREE in health.warning()


def _call(server, tool, **arguments):
    return [c.text for c in asyncio.run(server.handle_call_tool(tool, arguments))]


def test_replies_carry_the_warning_in_a_block_of_its_own(folder):
    server = PoE2BuildOptimizerMCP()
    server.data_health = DataHealth(folder)
    healthy = _call(server, "get_formula", formula_type="ehp")
    (folder / TREE).write_text("", encoding="utf-8")
    warning, *answer = _call(server, "get_formula", formula_type="ehp")
    assert warning.startswith("WARNING: game data on this PC is damaged")
    assert answer == healthy and len(healthy) == 1
    assert not _call(server, "clear_cache")[0].startswith("WARNING")


@pytest.fixture
def checkout(folder, tmp_path, monkeypatch):
    """The data folder as a git checkout that update_manager works on."""

    def git(*args):
        command = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
        command += ["-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args]
        subprocess.run(command, check=True, capture_output=True)

    git("init", "-q")
    git("add", "data")
    git("commit", "-q", "-m", "data")
    monkeypatch.setattr(update_manager, "_BASE_DIR", tmp_path)
    monkeypatch.setattr(update_manager, "_REPLACED_DIR", tmp_path / "replaced")
    return tmp_path


def _update_status(kind):
    layer = {"update_available": False, "checked": True, "reason": "current"}
    return {
        "update_available": False,
        "checked": True,
        "recommended_action": "Everything is current.",
        "data": {**layer, "local_tag": "a", "latest_tag": "a", "consent_mode": "notify"},
        "code": {**layer, "install_kind": kind, "current": "a", "latest": "a", "can_self_apply": 1},
    }


def test_check_for_updates_repairs_only_with_permission(checkout, folder, monkeypatch):
    monkeypatch.setattr(update_manager, "get_update_status", lambda network: _update_status("git"))
    good = json.loads((folder / TREE).read_text(encoding="utf-8"))
    (folder / TREE).write_bytes(b'{"rows": [1')
    (folder / "game/uniques/uniques.json").unlink()
    server = PoE2BuildOptimizerMCP()
    server.data_health = DataHealth(folder)

    report = _call(server, "check_for_updates")[0]
    assert "`data/psg_passive_nodes.json` is damaged" in report and "apply=true" in report
    assert (folder / TREE).read_bytes() == b'{"rows": [1'

    report = _call(server, "check_for_updates", apply=True)[0]
    assert "Repair: OK" in report and "Restart the MCP server" in report
    assert json.loads((folder / TREE).read_text(encoding="utf-8")) == good
    assert (folder / "game/uniques/uniques.json").exists()
    assert (checkout / "replaced" / "data" / TREE).read_bytes() == b'{"rows": [1'


def test_a_packaged_install_is_told_to_reinstall(folder, monkeypatch):
    monkeypatch.setattr(update_manager, "detect_install_kind", lambda: "packaged")
    result = update_manager.repair_damaged_data([TREE])
    assert not result["ok"] and "reinstall" in result["message"]


def test_the_tool_list_without_warning_names_real_tools():
    server = PoE2BuildOptimizerMCP()
    asyncio.run(server._options_of("health_check"))
    assert data_health.TOOLS_WITHOUT_GAME_DATA <= set(server._tool_options)
