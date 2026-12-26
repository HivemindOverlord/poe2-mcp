"""
get_live_game_state against logs shaped like a real one.

Replaying a real 217 MB log on 2026-12-26 showed the tool naming a party member
as the player in 28 of 137 checks, and calling a two-week-old log "CURRENT".
All names here are invented.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from src.api import client_log_reader
from src.api.client_log_reader import ClientLogReader
from src.mcp_server import PoE2BuildOptimizerMCP

START = datetime(2026, 12, 20, 12, 0, 0)
OPENING = "***** LOG FILE OPENING *****"


def _log(*bodies, start=START) -> str:
    """One line a minute, in the game's format."""
    lines = []
    for minute, body in enumerate(bodies):
        stamp = (start + timedelta(minutes=minute)).strftime("%Y/%m/%d %H:%M:%S")
        prefix = "" if body == OPENING else "123 3ef23347 [INFO Client 1] "
        lines.append(f"{stamp} {prefix}{body}")
    return "\n".join(lines) + "\n"


def _area(code="G1_3", level=3):
    return f'Generating level {level} area "{code}" with seed 7'


PARTY = [
    OPENING,
    ": Hero (Witch) is now level 40",
    ": Hero has been slain.",
    _area(),
    "[SCENE] Set Source [(null)]",
    "[SCENE] Set Source [Mud Burrow]",
    ": Friend has joined the area.",
    ": Friend (Monk) is now level 80",
    ": Friend has been slain.",
    "[SCENE] Set Source [Act 1]",
]


@pytest.fixture
def write(tmp_path):
    def _write(text):
        path = tmp_path / "logs" / "Client.txt"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    return _write


async def _call(path, **arguments) -> str:
    server = PoE2BuildOptimizerMCP()
    arguments["log_path"] = str(path)
    return (await server.handle_call_tool("get_live_game_state", arguments))[0].text


def test_party_members_are_not_the_player(write):
    state = ClientLogReader(write(_log(*PARTY))).get_current_state()
    assert (state["character"], state["level"], state["deaths"]) == ("Hero", 40, 1)
    events = ClientLogReader(write(_log(*PARTY))).get_recent_events()
    assert {e["character"] for e in events if e.get("other_player")} == {"Friend"}
    assert not {"scene", "party"} & {e["kind"] for e in events}


def test_area_has_its_display_name(write):
    state = ClientLogReader(write(_log(*PARTY))).get_current_state()
    assert (state["area_code"], state["area_name"]) == ("G1_3", "Mud Burrow")


def test_level_belongs_to_the_named_character(write):
    log = _log(": Old (Witch) is now level 40", ": New has been slain.")
    state = ClientLogReader(write(log)).get_current_state()
    assert (state["character"], state["level"], state["ascendancy_or_class"]) == ("New", None, None)


def test_looks_further_back_when_chat_filled_the_log(write):
    chat = ["#Someone: " + "x" * 200] * 6000  # over 1 MB
    state = ClientLogReader(write(_log(*PARTY[:3], *chat))).get_current_state()
    assert (state["character"], state["level"], state["deaths"]) == ("Hero", 40, 1)


def test_chat_cannot_pose_as_a_game_event(write):
    fake = f'#Troll: {_area("Fake", 99)}'
    state = ClientLogReader(write(_log(*PARTY, fake))).get_current_state()
    assert state["area_code"] == "G1_3"


def test_deaths_count_from_the_last_game_start(write):
    log = _log(*PARTY[:3], OPENING, ": Hero has been slain.", ": Hero has been slain.")
    assert ClientLogReader(write(log)).get_current_state()["deaths"] == 2


def test_a_folder_works_as_log_path(write):
    path = write(_log(*PARTY))
    for given in (path, path.parent, path.parent.parent, f'"{path}"'):
        assert ClientLogReader(given).log_path == path
    assert not ClientLogReader(path.parent.parent / "nothing").is_available()


def test_uses_the_most_recently_played_install(write, tmp_path, monkeypatch):
    import os

    newer = write("")
    older = tmp_path / "old.txt"
    older.write_text("")
    os.utime(older, (1, 1))
    monkeypatch.setattr(client_log_reader, "_DEFAULT_LOG_CANDIDATES", [str(older), str(newer)])
    monkeypatch.setattr(client_log_reader, "_steam_libraries", lambda: [])
    assert ClientLogReader().log_path == newer


@pytest.mark.asyncio
async def test_reply_says_live_or_how_old(write):
    old = await _call(write(_log(*PARTY)))
    assert old.startswith("# Last Known Game State") and "Not live" in old
    assert "Last area:** Mud Burrow" in old
    recent = datetime.now() - timedelta(minutes=len(PARTY))
    live = await _call(write(_log(*PARTY, start=recent)))
    assert live.startswith("# Live Game State") and "Not live" not in live
    assert "Current area:** Mud Burrow" in live


@pytest.mark.asyncio
async def test_reply_warns_when_the_character_is_from_an_earlier_session(write):
    text = await _call(write(_log(*PARTY[:3], OPENING, _area())))
    assert "switched characters" in text
    assert "switched characters" not in await _call(write(_log(*PARTY)))


@pytest.mark.asyncio
async def test_whispers_stay_private_unless_asked_for(write):
    path = write(_log(*PARTY, "@From Stranger: secret words"))
    text = await _call(path, include_recent_events=True)
    assert "**whisper**" in text and "Stranger" not in text and "secret" not in text
    text = await _call(path, include_recent_events=True, include_whispers=True)
    assert "Stranger" in text and "secret words" in text


@pytest.mark.asyncio
async def test_empty_log(write):
    text = await _call(write(""))
    assert "log is empty" in text and "Error" not in text
