"""
Libraries older than the server needs, and names of saved builds on a coarse clock.

Found by running the server on Python 3.10 with the oldest libraries pyproject.toml allowed:
mcp before 1.10 does not check a tool's input, so ``limit=-1`` gave a wrong list in silence.
"""

import asyncio
from datetime import datetime

import pytest

from src import library_versions, mcp_server
from src.library_versions import outdated
from src.pob import open_build


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """Requirements file and installed versions for one test."""
    file = tmp_path / "requirements.txt"
    file.write_text(
        "# comment\nmcp>=1.10.0,<2.0.0  # why\nsqlalchemy[asyncio]>=2.0.0\nplain\n",
        encoding="utf-8",
    )
    versions = {"mcp": "1.10.0", "sqlalchemy": "2.0.0"}

    def version(name):
        if name not in versions:
            raise library_versions.metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(library_versions.metadata, "version", version)
    return file, versions


@pytest.mark.parametrize("version", ["1.9.4", "1.3.0", "1.9", "0.99"])
def test_an_old_library_is_named(installed, version):
    file, versions = installed
    versions["mcp"] = version
    assert outdated(file) == [f"mcp {version} (1.10.0 or newer is needed)"]


@pytest.mark.parametrize("version", ["1.10", "1.10.0", "1.10.0rc1", "1.27.2", "2.0"])
def test_a_new_enough_library_is_fine(installed, version):
    file, versions = installed
    versions["mcp"] = version
    assert outdated(file) == []


def test_missing_libraries_and_files_are_not_old(installed, tmp_path):
    file, versions = installed
    versions.clear()
    assert outdated(file) == []
    assert outdated(tmp_path / "none.txt") == []


def test_this_environment_is_new_enough():
    assert outdated() == []


def test_health_check_names_an_old_library(monkeypatch):
    monkeypatch.setattr(mcp_server, "outdated", lambda: ["mcp 1.3.0 (1.10.0 or newer is needed)"])
    server = mcp_server.PoE2BuildOptimizerMCP()
    text = asyncio.run(server.handle_call_tool("health_check", {}))[0].text
    assert "Library too old: mcp 1.3.0 (1.10.0 or newer is needed)" in text
    assert "-m pip install -r" in text


def test_copies_saved_at_the_same_moment_do_not_overwrite_each_other(monkeypatch, tmp_path):
    calls = iter(range(1000))

    class Clock(datetime):  # the same time for five calls in a row
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 22, 0, 0, next(calls) // 5)

    monkeypatch.setattr(open_build, "datetime", Clock)
    paths = [open_build.write_copy(f"build {n}", "Mine", tmp_path) for n in range(13)]
    kept = sorted(tmp_path.glob("*.xml"))
    assert kept == paths[-open_build.KEEP_COPIES :]
    assert [p.read_text(encoding="utf-8") for p in kept] == [f"build {n}" for n in range(3, 13)]
