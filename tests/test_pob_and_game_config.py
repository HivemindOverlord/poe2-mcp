"""
The get_game_config tool had no test, only its reader. On odd paths it printed any INI file
it was pointed at, a credentials file included, and showed a page of "(unknown)"
for a folder or a broken file. Its act labels had a Cruel difficulty that PoE2
1.0 does not have. compare_to_top_players dropped its overview without a word.
"""

import asyncio
from types import SimpleNamespace

import pytest

from src.api import poe_ninja_ladder
from src.api.game_config_reader import _CONFIG_FILENAME, GameConfigReader
from src.mcp_server import PoE2BuildOptimizerMCP

CONFIG = """[LOGIN]
gateway_id=Testland
account_name=
[DISPLAY]
resolution_width=1920
resolution_height=1080
adapter_name=100% Test GPU
[GENERAL]
user_input_mode=wasd
[CACHED_DATA]
current_act_environment={act}
[ACTION_KEYS]
chat=13
"""


@pytest.fixture
def config(tmp_path):
    path = tmp_path / _CONFIG_FILENAME
    path.write_text(CONFIG.format(act=4), encoding="utf-8-sig")
    return path


def _ask(path, full=False):
    server = PoE2BuildOptimizerMCP()
    args = {"config_path": str(path), "full": full}
    return asyncio.run(server._handle_get_game_config(args))[0].text


@pytest.mark.parametrize("full", [False, True])
def test_other_files_are_refused(tmp_path, full):
    secret = tmp_path / "credentials"
    secret.write_text("[default]\nsecret_access_key = TOPSECRET\n", encoding="utf-8")
    text = _ask(secret, full)
    assert "TOPSECRET" not in text and "secret_access_key" not in text
    assert "not a readable PoE2 config" in text


@pytest.mark.parametrize("content", [b"", b"no ini at all", b"\xff\xfe[\x00L\x00"])
def test_broken_config_is_named_instead_of_unknowns(config, content):
    config.write_bytes(content)
    text = _ask(config)
    assert "not a readable PoE2 config" in text and "(unknown)" not in text


def test_summary_and_full(config):
    text = _ask(config)
    for part in ("Testland", "wasd", "1920x1080", "100% Test GPU", "Act 4"):
        assert part in text
    assert "`chat` = 13" in _ask(config, full=True)


def test_folder_and_quoted_path_work(config):
    assert GameConfigReader(config.parent).config_path == config
    assert GameConfigReader(f'"{config}"').is_game_config()


@pytest.mark.parametrize("act", range(1, 7))
def test_acts_are_the_six_of_1_0(config, act):
    config.write_text(CONFIG.format(act=act), encoding="utf-8")
    hint = GameConfigReader(config).get_summary()["current_act_hint"]
    assert hint.startswith(f"Act {act}") and "Cruel" not in hint


def test_missing_overview_is_explained(monkeypatch):
    class NoLeague:
        def __init__(self, **_):
            pass

        async def get_league_overview(self, slug):
            return None

        async def close(self):
            pass

    monkeypatch.setattr(poe_ninja_ladder, "LadderClient", NoLeague)
    server = PoE2BuildOptimizerMCP()
    server.char_fetcher = SimpleNamespace(
        rate_limiter=None, _to_poe_ninja_league_slug=lambda league: league.lower()
    )
    text = asyncio.run(server._ladder_overview_markdown("Not A League"))
    assert "Not A League" in text and "Conquerors of Wraeclast" in text
