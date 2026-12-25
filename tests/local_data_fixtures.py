"""
Fixtures for tests that check a maintainer's local data build.

They read files git does not track: the SQLite database filled by
scripts/populate_database.py and JSON dumps in data/. A clean checkout has
neither, so tests using these fixtures skip there and say what is missing.
Once the data exists, a bad count or value still fails.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text

from src.database.manager import DatabaseManager

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
GAME_TABLES = ("skill_gems", "support_gems", "passive_nodes")


def load_local_json(name: str):
    """Parse data/<name>, or skip the test if this checkout does not have it."""
    path = DATA_DIR / name
    if not path.exists():
        pytest.skip(f"local data file data/{name} not present")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest_asyncio.fixture
async def db():
    """The local database; skips when it holds no game data at all.

    A partly filled database does not skip: that is a real fault.
    """
    manager = DatabaseManager()
    await manager.initialize()
    try:
        async with manager.async_session() as session:
            rows = 0
            for table in GAME_TABLES:
                rows += (await session.execute(text(f"SELECT COUNT(*) FROM {table}"))).scalar()
        if rows == 0:
            pytest.skip("local database has no game data (run scripts/populate_database.py)")
        yield manager
    finally:
        await manager.close()


@pytest.fixture
def merged_tree():
    """Merged passive tree dump."""
    return load_local_json("merged_passive_tree.json")


@pytest.fixture
def pob_skills():
    """PoB skill dump."""
    return load_local_json("pob_complete_skills.json")


@pytest.fixture
def source_skills(pob_skills):
    """Alias used by the skill validation tests."""
    return pob_skills
