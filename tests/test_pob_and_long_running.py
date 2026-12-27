"""The server runs for days: the log stays small, the cache is cleaned, big files load once."""

import json
import logging
import os

import pytest

from src.api import cache_manager
from src.api.cache_manager import CacheManager
from src.calculator import v2_spell_db, weapon_crafter
from src.data.shared_json import load_shared_json
from src.item_mod_rules import load_mods
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer import gem_synergy_calculator
from src.utils.log_text import log_level, short_arguments


def test_long_arguments_are_cut_and_short_ones_kept():
    line = short_arguments({"pob_code": "e" * 40_000, "limit": 5, "skills": ["Fireball"]})
    assert len(line) < 400 and "40002 characters" in line
    assert "'limit': 5" in line and "'skills': ['Fireball']" in line
    assert short_arguments({}) == "{}"


@pytest.mark.asyncio
async def test_a_build_is_not_written_to_the_log(capsys):
    server = PoE2BuildOptimizerMCP()
    build = {"name": "Test", "items": [{"id": n, "mods": ["x" * 50]} for n in range(500)]}
    await server._dispatch_tool("validate_build_constraints", {"character_data": build})
    log = capsys.readouterr().err
    assert "Tool called: validate_build_constraints" in log and len(log) < 5_000


@pytest.mark.parametrize(
    "name,level",
    [("DEBUG", logging.DEBUG), (" warning ", logging.WARNING), ("loud", logging.INFO)],
)
def test_log_level_setting(name, level):
    assert log_level(name) == level


@pytest.mark.asyncio
async def test_expired_entries_are_removed_at_start(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_manager, "CACHE_DIR", tmp_path)
    first = CacheManager()
    await first.initialize()
    await first.set("old", {"a": 1}, ttl=-1)
    await first.set("current", {"b": 2}, ttl=600)
    await first.close()

    second = CacheManager()
    await second.initialize()
    try:
        assert (await second.get_statistics())["l3_sqlite_items"] == 1
        assert await second.get("current") == {"b": 2}
    finally:
        await second.close()


def test_large_files_are_held_once(monkeypatch):
    # Other tests may have pushed these files out of the shared store since they were read.
    monkeypatch.setattr(v2_spell_db, "_CACHE", None)
    monkeypatch.setattr(weapon_crafter, "_DATA", None)
    skills = v2_spell_db._load_v2_skills()
    assert skills is load_shared_json(gem_synergy_calculator.SKILL_GEMS_V2_PATH)["skills"]
    mods = {mod["mod_id"]: mod for mod in load_mods(weapon_crafter._MODS_PATH)["mods"]}
    assert weapon_crafter._load()["mods"]["IncreasedLife5"] is mods["IncreasedLife5"]


def test_a_changed_file_is_read_again(tmp_path):
    path = tmp_path / "data.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    assert load_shared_json(path) == {"a": 1}
    path.write_text(json.dumps({"a": 2}), encoding="utf-8")
    os.utime(path, ns=(1, 1))
    assert load_shared_json(path) == {"a": 2}
