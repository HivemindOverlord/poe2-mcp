"""
pob_status and pob_install_addon on throwaway PoB folders.

Found by running both tools on copies of a real packaged PoB: adding one line rewrote every
line ending in Launch.lua, the PoE1 program was accepted, pasted paths were refused, and an
outdated addon was never reported. No PoB, no network, never the real install.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import installer
from src.pob.client import PoBClient

LAUNCH = (
    """#@ SimpleGraphic
APP_NAME = "Path of Building (PoE2)"
function launch:OnInit()
\t\terrMsg = PCall(self.main.Init, self.main)
\t\tif errMsg then
\t\t\tself:ShowErrMsg("In 'Init': %s", errMsg)
\t\tend
end
""".encode()
    + b"-- caf\xe9\n"
)  # not UTF-8 on purpose


def make_pob(root: Path, launch: bytes = LAUNCH, src: bool = False) -> Path:
    folder = root / "src" if src else root
    folder.mkdir(parents=True)
    (folder / "Launch.lua").write_bytes(launch)
    (root / "Path of Building-PoE2.exe").write_bytes(b"x")
    return root


@pytest.fixture
def call(monkeypatch):
    """call(tool, pob, live=None, **args) -> reply; only ``pob`` can be found, and a bridge
    answers only when ``live`` gives its addon version."""
    server = PoE2BuildOptimizerMCP()

    def run(tool: str, pob: Optional[Path], live: Optional[str] = None, **args: Any) -> str:
        monkeypatch.delenv("POE2_POB_PATH", raising=False)
        monkeypatch.setenv("POB_PATH", str(pob or "no-such-folder"))
        monkeypatch.setattr(installer, "_candidate_install_paths", lambda: [])
        client = PoBClient(port=49999)
        client.ping = lambda: {"status": "ok", "version": live}
        monkeypatch.setattr(PoBClient, "find_bridge", lambda **k: client if live else None)
        return asyncio.run(getattr(server, f"_handle_{tool}")(args))[0].text

    yield run
    asyncio.run(server.cleanup())


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
@pytest.mark.parametrize("src", [False, True])
def test_only_one_line_is_added_and_uninstall_restores_it(tmp_path, newline, src):
    original = LAUNCH.replace(b"\n", newline)
    pob = make_pob(tmp_path / "pob", original, src)
    launch = (pob / "src" if src else pob) / "Launch.lua"
    assert installer.install_addon(pob)["success"]
    patched = launch.read_bytes().split(newline)
    added = [x for x in patched if b"Addons/init.lua" in x]
    assert len(added) == 1
    patched.remove(added[0])
    assert newline.join(patched) == original
    assert (launch.parent / installer.LAUNCH_BACKUP_NAME).read_bytes() == original
    assert installer.uninstall_addon(pob)["success"]
    assert launch.read_bytes() == original
    assert sorted(p.name for p in launch.parent.iterdir() if p.suffix != ".exe") == ["Launch.lua"]


@pytest.mark.parametrize("shape", ['"{}"', " {} ", "{}/Path of Building-PoE2.exe", "{}/Launch.lua"])
def test_pasted_paths_work(call, tmp_path, shape):
    pob = make_pob(tmp_path / "my pob")
    text = call("pob_install_addon", None, pob_path=shape.format(pob))
    assert text.startswith("Installed") and f"PoB: {pob}" in text


def test_src_folder_means_its_parent(tmp_path):
    pob = make_pob(tmp_path / "pob", src=True)
    assert installer.normalize_pob_path(pob / "src") == pob


def test_poe1_program_is_left_alone(call, tmp_path):
    poe1 = make_pob(tmp_path / "pob1", LAUNCH.replace(b" (PoE2)", b""))
    text = call("pob_install_addon", None, pob_path=str(poe1))
    assert "Path of Exile 1, nothing was changed" in text
    assert not (poe1 / "Addons").exists() and b"init.lua" not in (poe1 / "Launch.lua").read_bytes()
    assert installer.find_pob_installation([poe1]) != poe1


@pytest.mark.parametrize("live", [None, installer.bundled_addon_version()])
def test_line_removed_by_an_update_is_put_back(call, tmp_path, live):
    """Also while an older PoB window still answers: the next start would lack the addon."""
    pob = make_pob(tmp_path / "pob")
    installer.install_addon(pob)
    (pob / "Launch.lua").write_bytes(LAUNCH)
    text = call("pob_status", pob, live)
    assert "It is back now." in text
    assert ("Restart PoB." in text) == (live is None)
    assert installer.is_addon_installed(pob)["installed"]


def test_status_never_installs_on_its_own(call, tmp_path):
    pob = make_pob(tmp_path / "pob")
    assert "Addon not installed. Use pob_install_addon" in call("pob_status", pob)
    assert not (pob / "Addons").exists() and (pob / "Launch.lua").read_bytes() == LAUNCH


def test_outdated_addon_is_reported_and_replaced(call, tmp_path):
    pob = make_pob(tmp_path / "pob")
    installer.install_addon(pob)
    bridge = pob / "Addons" / "MCPBridge" / "bridge.lua"
    # other line endings are not another version
    bridge.write_bytes(bridge.read_bytes().replace(b"\r\n", b"\n"))
    assert "not the version" not in call("pob_status", pob)
    bridge.write_bytes(b"-- old\n")
    text = call("pob_status", pob)
    assert "not the version this server ships" in text and "MCPBridge/bridge.lua" in text
    call("pob_install_addon", pob)
    assert "not the version" not in call("pob_status", pob)


def test_running_pob_with_an_older_addon_needs_a_restart(call, tmp_path):
    pob = make_pob(tmp_path / "pob")
    installer.install_addon(pob)
    text = call("pob_status", pob, live="0.9.0")
    assert "PoB still runs addon 0.9.0" in text and "Restart PoB." in text
    assert "->" not in call("pob_status", pob, live=installer.bundled_addon_version())


def test_no_pob_at_all(call):
    assert "pob_install_addon with pob_path" in call("pob_status", None)
