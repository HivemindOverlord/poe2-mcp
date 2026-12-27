"""
The server in an install folder it may not write to (Program Files, an administrator's
pip install, a read-only container).

Before: it died while starting ("Connection closed"), or hung for good after downloading
the game data, because tempfile keeps retrying in a write-protected Windows folder.
"""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from src import writable_paths
from src.config import Settings
from src.data import data_distributor

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def locked(tmp_path):
    """A folder with a data/ folder in it that this user may read but not write to."""
    folder = tmp_path / "install"
    (folder / "data").mkdir(parents=True)
    if os.name == "nt":
        user = os.environ["USERNAME"]
        deny = [f"{user}:(OI)(CI)(WD,AD,WEA,WA,DC,DE)"]
        subprocess.run(["icacls", str(folder), "/deny", *deny], check=True, capture_output=True)
        yield folder
        subprocess.run(["icacls", str(folder), "/remove:d", user], check=True, capture_output=True)
        return
    if os.geteuid() == 0:
        pytest.skip("root may write everywhere")
    for path in (folder / "data", folder):
        path.chmod(0o555)
    yield folder
    for path in (folder, folder / "data"):
        path.chmod(0o755)


@pytest.fixture
def own_folder(locked, tmp_path, monkeypatch):
    """Use ``locked`` as the install folder and a fresh folder as the user's own."""
    own = tmp_path / "own"
    monkeypatch.setattr(writable_paths, "BASE_DIR", locked)
    monkeypatch.setattr(writable_paths, "fallback_roots", lambda: [own])
    writable_paths.writable_dir.cache_clear()
    yield own
    writable_paths.writable_dir.cache_clear()


def test_a_normal_install_keeps_its_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(writable_paths, "BASE_DIR", tmp_path)
    writable_paths.writable_dir.cache_clear()
    assert writable_paths.writable_dir("cache") == tmp_path / "cache"
    assert list((tmp_path / "cache").iterdir()) == []  # the write test leaves nothing
    writable_paths.writable_dir.cache_clear()


def test_a_file_held_by_a_virus_scanner_does_not_look_like_a_lock(tmp_path, monkeypatch):
    def held(self, missing_ok=False):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "unlink", held)
    assert writable_paths.can_write(tmp_path)


def test_a_locked_install_uses_the_users_folder(own_folder):
    for name in ("cache", "logs", "data"):
        assert writable_paths.writable_dir(name) == own_folder / name


def test_the_database_moves_out_of_a_locked_install(locked, own_folder, monkeypatch):
    monkeypatch.setattr("src.config.BASE_DIR", locked)
    url = Settings(DATABASE_URL="sqlite:///data/poe2_optimizer.db").DATABASE_URL
    assert url == f"sqlite:///{(own_folder / 'data' / 'poe2_optimizer.db').as_posix()}"


def test_a_database_elsewhere_stays_where_the_user_put_it(tmp_path):
    url = f"sqlite:///{(tmp_path / 'mine.db').as_posix()}"
    assert Settings(DATABASE_URL=url).DATABASE_URL == url


def test_installing_data_into_a_locked_folder_fails_at_once(locked, tmp_path, monkeypatch):
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("x.json", "{}")
    monkeypatch.setattr(data_distributor, "_DATA_DIR", locked / "data")

    def no_retries(*args, **kwargs):  # the hang, as a failure
        raise AssertionError("tempfile must not be used in a locked folder")

    monkeypatch.setattr(data_distributor.tempfile, "TemporaryDirectory", no_retries)
    with pytest.raises(PermissionError, match="cannot write"):
        data_distributor.install_bundle(bundle)


@pytest.mark.parametrize("consent, ok", [(False, True), (True, False)])
def test_nothing_is_downloaded_for_a_locked_folder(locked, monkeypatch, consent, ok):
    monkeypatch.delenv("POE2_MCP_NO_DATA_FETCH", raising=False)
    monkeypatch.setattr(data_distributor, "_DATA_DIR", locked / "data")
    monkeypatch.setattr(data_distributor, "needs_update", lambda: (True, "no local data"))
    monkeypatch.setattr(
        data_distributor, "download_and_install", lambda release: pytest.fail("downloaded")
    )
    result, message = data_distributor.ensure_data_current(consent=consent)
    assert result is ok and "write-protected" in message


def test_the_server_works_with_nowhere_to_write():
    code = """
import asyncio, os, sys
from src import writable_paths
writable_paths.can_write = lambda folder: False
from src.config import settings
assert settings.DATABASE_URL.endswith(":memory:"), settings.DATABASE_URL
from src.mcp_server import PoE2BuildOptimizerMCP
async def main():
    server = PoE2BuildOptimizerMCP()
    await server.initialize()
    found = await server.handle_call_tool("inspect_keystone", {"keystone_name": "Chaos Inoculation"})
    health = await server.handle_call_tool("health_check", {})
    print(found[0].text, health[0].text)
asyncio.run(main())
sys.stdout.flush()
os._exit(0)
"""
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
    env.pop("DATABASE_URL", None)
    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, cwd=ROOT, env=env, timeout=90
    )
    output = run.stdout.decode("utf-8")
    assert "Maximum Life is 1" in output, run.stderr.decode("utf-8", "replace")[-1500:]
    assert "Database connected" in output
