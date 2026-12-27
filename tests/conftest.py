"""Fixtures for every test."""

import pytest

from src.utils import pob_turns


@pytest.fixture(autouse=True)
def own_pob_lock(tmp_path_factory, monkeypatch):
    """A lock file per test: the real one is shared with every running copy of the server."""
    path = tmp_path_factory.mktemp("pob_lock") / "pob.lock"
    monkeypatch.setattr(pob_turns, "_default_lock_file", lambda: path)
