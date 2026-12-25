"""
Tests for data_distributor.download_and_install (#269).

mkstemp's open handle was never closed, so on Windows deleting the temp zip
raised WinError 32 after the data had already been installed, and
ensure_data_current() crashed instead of returning its status.
"""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.data import data_distributor  # noqa: E402

RELEASE = {
    "tag_name": "data-v9.9.9-1",
    "assets": [
        {
            "name": data_distributor.BUNDLE_ASSET_NAME,
            "browser_download_url": "https://example.invalid/poe2-data.zip",
        }
    ],
}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Private data/ and temp dirs, a fake download, and a record of mkstemp fds."""
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    data_dir = tmp_path / "data"
    monkeypatch.setattr(data_distributor, "_DATA_DIR", data_dir)
    monkeypatch.setattr(data_distributor, "_VERSION_FILE", data_dir / "version.json")

    fds = []
    real_mkstemp = tempfile.mkstemp

    def mkstemp(suffix=""):
        fd, name = real_mkstemp(suffix=suffix, dir=temp_dir)
        fds.append(fd)
        return fd, name

    def urlretrieve(url, path):
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("version.json", '{"release_tag": "data-v9.9.9-1"}')

    monkeypatch.setattr(data_distributor.tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(data_distributor.urllib.request, "urlretrieve", urlretrieve)
    return {"temp": temp_dir, "data": data_dir, "fds": fds}


def test_install_closes_handle_and_removes_zip(sandbox):
    assert data_distributor.download_and_install(RELEASE) is True
    assert (sandbox["data"] / "version.json").exists()
    assert list(sandbox["temp"].iterdir()) == []
    # Checked on every OS: Linux deletes open files, so only the fd shows the leak.
    (fd,) = sandbox["fds"]
    with pytest.raises(OSError):
        os.fstat(fd)


def test_failed_download_returns_false_and_removes_zip(sandbox, monkeypatch):
    def broken(url, path):
        raise OSError("connection reset")

    monkeypatch.setattr(data_distributor.urllib.request, "urlretrieve", broken)
    assert data_distributor.download_and_install(RELEASE) is False
    assert list(sandbox["temp"].iterdir()) == []


def test_undeletable_zip_does_not_fail_the_install(sandbox, monkeypatch):
    def locked(self, missing_ok=False):
        raise PermissionError("[WinError 32] file in use")

    monkeypatch.setattr(Path, "unlink", locked)
    assert data_distributor.download_and_install(RELEASE) is True


def test_ensure_data_current_reports_the_update(sandbox, monkeypatch):
    monkeypatch.delenv("POE2_MCP_NO_DATA_FETCH", raising=False)
    monkeypatch.setattr(data_distributor, "get_latest_release_info", lambda: RELEASE)
    assert data_distributor.ensure_data_current(consent=True) == (
        True,
        "updated to data-v9.9.9-1",
    )
