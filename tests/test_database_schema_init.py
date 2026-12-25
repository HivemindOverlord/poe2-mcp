"""
Tests for first-run database creation (#268).

Two servers starting together on a fresh install raced: both saw an empty
database, both ran CREATE TABLE, and the slower one failed to start with
"table items already exists".
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
from pathlib import Path

import pytest
from sqlalchemy import event

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.database.manager import DatabaseManager  # noqa: E402
from src.database.models import Base  # noqa: E402


def _tables(path: Path) -> set:
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _initialize(path: Path) -> None:
    async def run() -> None:
        manager = DatabaseManager(f"sqlite:///{path.as_posix()}")
        try:
            await manager.initialize()
        finally:
            await manager.close()

    asyncio.run(run())


def test_initialize_creates_all_tables_and_is_repeatable(tmp_path):
    db = tmp_path / "fresh.db"
    _initialize(db)
    _initialize(db)
    assert set(Base.metadata.tables) <= _tables(db)


def test_initialize_adds_only_the_missing_tables(tmp_path):
    """An older database keeps its rows and gains the new tables."""
    db = tmp_path / "partial.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items (name) VALUES ('kept')")
    conn.commit()
    conn.close()

    _initialize(db)

    assert set(Base.metadata.tables) <= _tables(db)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM items").fetchall() == [("kept",)]
    conn.close()


def test_initialize_survives_another_process_creating_the_tables(tmp_path):
    """Replays the #268 interleaving deterministically.

    A second connection holds the write lock with every table created but not
    committed. The manager therefore sees an empty database, and must wait for
    the lock and re-check rather than fail on CREATE TABLE.
    """
    db = tmp_path / "race.db"
    template = tmp_path / "template.db"
    _initialize(template)
    source = sqlite3.connect(template)
    ddl = [r[0] for r in source.execute("SELECT sql FROM sqlite_master WHERE type='table'")]
    source.close()

    other = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    for statement in ddl:
        other.execute(statement)

    # Release the lock shortly after the manager's first look at the database.
    looked = threading.Event()

    def commit_after_look() -> None:
        looked.wait(10)
        threading.Event().wait(0.3)
        other.execute("COMMIT")

    async def run() -> None:
        manager = DatabaseManager(f"sqlite:///{db.as_posix()}")

        @event.listens_for(manager.engine.sync_engine, "after_cursor_execute")
        def _mark(conn, cursor, statement, parameters, context, executemany):
            looked.set()

        try:
            await manager.initialize()
        finally:
            await manager.close()

    committer = threading.Thread(target=commit_after_look)
    committer.start()
    try:
        asyncio.run(run())
    finally:
        looked.set()
        committer.join()
        other.close()
    assert set(Base.metadata.tables) <= _tables(db)


def test_initialized_database_opens_while_another_process_writes(tmp_path):
    """No lock is needed once the tables exist, so startup never waits."""
    db = tmp_path / "busy.db"
    _initialize(db)
    writer = sqlite3.connect(db, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        _initialize(db)
    except Exception as e:  # pragma: no cover - failure path
        pytest.fail(f"initialize() needed the write lock on a complete database: {e}")
    finally:
        writer.execute("ROLLBACK")
        writer.close()
