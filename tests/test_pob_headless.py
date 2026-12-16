"""
Tests for src/pob/headless.py (headless PoB bridge).

Everything except the `pob_headless` test runs without PoB: a fake install
is built in tmp_path and subprocess/ping are mocked. The live test launches a
real headless PoB on port 49200+ and is skipped unless POE2_MCP_RUN_HEADLESS=1.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

import pytest

from src.pob import headless
from src.pob.headless import HeadlessError

REPO_CONFIG = (
    Path(__file__).resolve().parents[1]
    / "pob_addon"
    / "src"
    / "Addons"
    / "MCPBridge"
    / "config.lua"
)

LAUNCH_LUA = (
    "function launch:OnInit()\n"
    "\tif errMsg then\n"
    "\t\tself:ShowErrMsg(\"In 'Init': %s\", errMsg)\n"
    "\tend\n"
    "end\n"
)


def make_fake_install(root: Path) -> Path:
    """A minimal root-layout PoB install (what the packaged release looks like)."""
    root.mkdir(parents=True)
    (root / "Launch.lua").write_text(LAUNCH_LUA, encoding="utf-8")
    (root / "GameVersions.lua").write_text("-- versions", encoding="utf-8")
    (root / "UpdateCheck.lua").write_text("-- update", encoding="utf-8")
    (root / "manifest.xml").write_text("<PoBVersion v='1'/>", encoding="utf-8")
    for d in headless.COPY_DIRS:
        (root / d).mkdir()
        (root / d / "file.lua").write_text(f"-- {d}", encoding="utf-8")
    for dll in headless.RUNTIME_DLLS:
        (root / dll).write_bytes(b"MZ")
    return root


STUBS_NAME = headless.RUNTIME_STUBS


@pytest.fixture
def fake_install(tmp_path: Path) -> Path:
    return make_fake_install(tmp_path / "PoB")


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    return tmp_path / "cache"


# ---------------------------------------------------------------------------
# Install detection
# ---------------------------------------------------------------------------


def test_not_installed_raises_clear_error():
    with mock.patch.object(headless.installer, "find_pob_installation", return_value=None):
        with pytest.raises(HeadlessError, match="not installed"):
            headless.resolve_runtime()


def test_start_headless_not_installed_spawns_nothing():
    with (
        mock.patch.object(headless.installer, "find_pob_installation", return_value=None),
        mock.patch.object(headless, "port_is_free", return_value=True),
        mock.patch.object(headless.subprocess, "Popen") as popen,
    ):
        with pytest.raises(HeadlessError, match="not installed"):
            headless.start_headless(49250)
    popen.assert_not_called()


def test_missing_runtime_dll_reported(fake_install: Path):
    (fake_install / "lua51.dll").unlink()
    with pytest.raises(HeadlessError, match="lua51.dll"):
        headless.resolve_runtime(fake_install)


def test_src_layout_uses_runtime_folder(tmp_path: Path):
    root = tmp_path / "clone"
    (root / "src").mkdir(parents=True)
    (root / "src" / "Launch.lua").write_text(LAUNCH_LUA, encoding="utf-8")
    (root / "runtime" / "lua").mkdir(parents=True)
    for dll in headless.RUNTIME_DLLS:
        (root / "runtime" / dll).write_bytes(b"MZ")
    rt = headless.resolve_runtime(root)
    assert rt.tree_dir == root / "src"
    assert rt.runtime_dir == root / "runtime"


def test_working_copy_needs_no_pob_source_checkout(fake_install: Path, cache_dir: Path):
    """A packaged install alone is enough: the runtime stubs come from this repo."""
    wc = headless.ensure_working_copy(fake_install, cache_dir)
    stubs = (wc.path / STUBS_NAME).read_text(encoding="utf-8")
    assert "function SetCallback" in stubs and "function PLoadModule" in stubs
    bridge = (wc.path / headless.BRIDGE_LUA).read_text(encoding="utf-8")
    assert 'dofile("RuntimeStubs.lua")' in bridge


def test_runtime_stubs_cover_the_host_api():
    """Globals the GUI host provides that PoB calls at load or calc time."""
    text = headless._runtime_stubs_source().read_text(encoding="utf-8")
    for name in (
        "SetMainObject",
        "NewImageHandle",
        "GetScreenSize",
        "SetDrawColor",
        "DrawString",
        "DrawStringWidth",
        "StripEscapes",
        "NewFileSearch",
        "LoadModule",
        "PLoadModule",
        "PCall",
        "ConPrintf",
        "LaunchSubScript",
        "IsKeyDown",
        "Copy",
        "Paste",
        "Deflate",
        "Inflate",
    ):
        assert name in text, name


# ---------------------------------------------------------------------------
# Working copy refresh
# ---------------------------------------------------------------------------


def test_first_run_copies_tree_and_overlay(fake_install: Path, cache_dir: Path):
    wc = headless.ensure_working_copy(fake_install, cache_dir)
    assert wc.refreshed
    for d in headless.COPY_DIRS:
        assert (wc.path / d / "file.lua").is_file()
    assert not (wc.path / "manifest.xml").exists()  # keeps PoB in dev mode (settings stay in copy)
    assert (wc.path / "Addons" / "init.lua").is_file()
    assert (wc.path / "Addons" / "MCPBridge" / "bridge.lua").is_file()
    assert (wc.path / headless.BRIDGE_LUA).is_file()
    assert (wc.path / STUBS_NAME).is_file()
    assert (wc.path / "user").is_dir()
    # The copy's Launch.lua is hooked; the install's is untouched.
    assert headless.installer.ADDON_LOADER_MARKER in (wc.path / "Launch.lua").read_text()
    assert (fake_install / "Launch.lua").read_text() == LAUNCH_LUA
    assert not (fake_install / "Addons").exists()


def test_second_run_reuses_copy(fake_install: Path, cache_dir: Path):
    headless.ensure_working_copy(fake_install, cache_dir)
    with mock.patch.object(headless, "_copy_tree") as copy_tree:
        wc = headless.ensure_working_copy(fake_install, cache_dir)
    copy_tree.assert_not_called()
    assert not wc.refreshed


def test_install_change_triggers_recopy(fake_install: Path, cache_dir: Path):
    headless.ensure_working_copy(fake_install, cache_dir)
    (fake_install / "manifest.xml").write_text("<PoBVersion v='2'/>", encoding="utf-8")
    (fake_install / "Data" / "file.lua").write_text("-- updated", encoding="utf-8")
    wc = headless.ensure_working_copy(fake_install, cache_dir)
    assert wc.refreshed
    assert (wc.path / "Data" / "file.lua").read_text() == "-- updated"
    assert not (cache_dir / "tree.tmp").exists()


def test_overlay_change_reapplies_without_recopy(
    fake_install: Path, cache_dir: Path, tmp_path: Path
):
    headless.ensure_working_copy(fake_install, cache_dir)
    new_stubs = tmp_path / "newstubs.lua"
    new_stubs.write_text("-- new stubs", encoding="utf-8")
    with (
        mock.patch.object(headless, "_runtime_stubs_source", return_value=new_stubs),
        mock.patch.object(headless, "_copy_tree") as copy_tree,
    ):
        wc = headless.ensure_working_copy(fake_install, cache_dir)
    copy_tree.assert_not_called()
    assert (wc.path / STUBS_NAME).read_text() == "-- new stubs"


# ---------------------------------------------------------------------------
# Port / env handling
# ---------------------------------------------------------------------------


def test_copy_config_reads_port_from_env(fake_install: Path, cache_dir: Path):
    wc = headless.ensure_working_copy(fake_install, cache_dir)
    cfg = (wc.path / "Addons" / "MCPBridge" / "config.lua").read_text()
    assert 'os.getenv("POB_BRIDGE_PORT")' in cfg
    assert cfg.count("MCPConfig.PORT =") == 1


def test_repo_gui_config_keeps_fixed_port():
    """The GUI add-on's default behaviour is unchanged: fixed 49085, no env."""
    text = REPO_CONFIG.read_text(encoding="utf-8")
    assert "MCPConfig.PORT = 49085" in text
    assert "POB_BRIDGE_PORT" not in text


def test_patch_config_port_requires_port_line():
    with pytest.raises(HeadlessError):
        headless.patch_config_port("MCPConfig = {}\n")


@pytest.mark.parametrize("port", [80, 70000, 49085, 49088])
def test_validate_port_rejects(port):
    with pytest.raises(HeadlessError):
        headless.validate_port(port)


def test_validate_port_accepts():
    assert headless.validate_port(49200) == 49200


def test_port_from_env(monkeypatch):
    monkeypatch.setenv("POB_BRIDGE_PORT", "49210")
    assert headless.port_from_env() == 49210
    monkeypatch.setenv("POB_BRIDGE_PORT", "junk")
    assert headless.port_from_env() == headless.DEFAULT_HEADLESS_PORT


def test_build_env(tmp_path: Path):
    env = headless.build_env(49205, tmp_path / "copy", tmp_path / "rt", base={"PATH": "X"})
    assert env["POB_BRIDGE_PORT"] == "49205"
    assert env["POB_HEADLESS_DIR"].endswith("/copy")
    assert env["POB_HEADLESS_USER"].endswith("/copy/user")
    assert env["POB_ZLIB"].endswith("/rt/zlib1.dll")
    assert env["PATH"].startswith(str(tmp_path / "rt"))


def test_boot_chunk_points_at_runtime(tmp_path: Path):
    chunk = headless.build_boot_chunk(tmp_path / "Po B")
    rt = (tmp_path / "Po B").as_posix()
    assert f'"{rt}/lua/?.lua;' in chunk
    assert f'"{rt}/?.dll;"' in chunk
    assert 'dofile("HeadlessBridge.lua")' in chunk


def test_busy_port_refused():
    with (
        mock.patch.object(headless, "port_is_free", return_value=False),
        mock.patch.object(headless.subprocess, "Popen") as popen,
    ):
        with pytest.raises(HeadlessError, match="in use"):
            headless.start_headless(49251)
    popen.assert_not_called()


# ---------------------------------------------------------------------------
# Start / stop with a mocked subprocess
# ---------------------------------------------------------------------------


class FakeProc:
    def __init__(self, returncode=None):
        self.pid = 4242
        self.returncode = returncode
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_start_and_stop_with_mocked_process(fake_install: Path, cache_dir: Path):
    proc = FakeProc()
    with (
        mock.patch.object(headless, "port_is_free", return_value=True),
        mock.patch.object(headless.subprocess, "Popen", return_value=proc) as popen,
        mock.patch("src.pob.client.PoBClient.ping", return_value={"status": "ok"}),
    ):
        port = headless.start_headless(49252, pob_path=fake_install, cache_dir=cache_dir, timeout=5)
    assert port == 49252
    cmd = popen.call_args.args[0]
    assert cmd[1:4] == ["-m", "src.pob.headless", "--port"]
    assert "49252" in cmd and "--no-refresh" in cmd and "--parent-pid" in cmd
    assert headless.running_headless() == {49252: 4242}
    assert headless.stop_headless(49252) is True
    assert proc.terminated
    assert headless.running_headless() == {}
    assert headless.stop_headless(49252) is False


def test_start_reports_early_exit(fake_install: Path, cache_dir: Path):
    proc = FakeProc(returncode=2)
    with (
        mock.patch.object(headless, "port_is_free", return_value=True),
        mock.patch.object(headless.subprocess, "Popen", return_value=proc),
    ):
        with pytest.raises(HeadlessError, match="exited"):
            headless.start_headless(49253, pob_path=fake_install, cache_dir=cache_dir, timeout=5)
    assert headless.running_headless() == {}


def test_pobclient_start_headless_is_opt_in():
    from src.pob.client import PoBClient

    with mock.patch.object(headless, "start_headless", return_value=49255) as start:
        client = PoBClient.start_headless(port=49255, timeout=7, startup_timeout=9)
    start.assert_called_once_with(49255, timeout=9)
    assert client.port == 49255 and client.timeout == 7
    assert PoBClient().port == 49085  # default GUI path unchanged


def test_main_reports_missing_install(capsys):
    with mock.patch.object(headless.installer, "find_pob_installation", return_value=None):
        assert headless.main(["--port", "49254"]) == 2
    assert "not installed" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Live (launches a real headless PoB; skipped by default)
# ---------------------------------------------------------------------------


@pytest.mark.pob_headless
@pytest.mark.skipif(
    os.environ.get("POE2_MCP_RUN_HEADLESS") != "1",
    reason="launches a real headless PoB; set POE2_MCP_RUN_HEADLESS=1",
)
def test_live_headless_ping():
    from src.pob.client import PoBClient

    port = headless.start_headless(int(os.environ.get("POE2_MCP_HEADLESS_TEST_PORT", "49200")))
    try:
        assert PoBClient(port=port, timeout=10).ping()["status"] == "ok"
    finally:
        headless.stop_headless(port)
