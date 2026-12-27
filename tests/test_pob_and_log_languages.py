"""
get_live_game_state for players who do not play in English.

The game writes log lines such as "X has been slain." in the player's language. Only the
English ones were read, so character, level, deaths and AFK stayed unknown in the other
ten languages. The sentences here are the game's own (backenderrors.datc64, 1.0.1).
"""

import pytest

from src.api.client_log_languages import CLASS_NAMES, MESSAGES
from src.api.client_log_reader import ClientLogReader

PREFIX = "2026/12/26 10:00:{:02d} 77406656 3ef23347 [INFO Client 29396] {}"
NAMES = {
    "russian": "ТёмнаяВедьма",
    "korean": "어둠의마녀",
    "japanese": "闇の魔女",
    "traditional chinese": "黑暗女巫",
    "thai": "แม่มด",
}


def _reader(tmp_path, bodies):
    log = tmp_path / "Client.txt"
    lines = [PREFIX.format(i, body) for i, body in enumerate(bodies)]
    log.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    return ClientLogReader(log)


def test_every_game_language_is_known():
    assert set(MESSAGES) == {
        "english",
        "french",
        "german",
        "japanese",
        "korean",
        "portuguese",
        "russian",
        "spanish",
        "thai",
        "traditional chinese",
        "turkish",
    }


@pytest.mark.parametrize("language", sorted(MESSAGES))
def test_state_is_read_in_every_language(tmp_path, language):
    say, mine = MESSAGES[language], NAMES.get(language, "Élodîe_Ñandú")
    state = _reader(
        tmp_path,
        [
            ": " + say["joined"].format("Friend"),
            ": " + say["level_up"].format(mine, "Lich", 66),
            ": " + say["level_up"].format("Friend", "Lich", 90),
            ": " + say["death"].format(mine),
            ": " + say["death"].format("Friend"),
            ": " + say["afk_on"].format("back soon"),
        ],
    ).get_current_state()
    assert (state["character"], state["level"], state["ascendancy_or_class"]) == (mine, 66, "Lich")
    assert state["deaths"] == 1 and state["afk"] is True


@pytest.mark.parametrize("language", sorted(MESSAGES))
def test_other_messages_in_every_language(tmp_path, language):
    say = MESSAGES[language]
    events = _reader(
        tmp_path,
        [
            ": " + say["afk_off"],
            ": " + say["identified"].format(7),
            f"@{say['whisper_from']} Buyer: hello",
            f"@{say['whisper_to']} Buyer: hi",
        ],
    ).get_recent_events()
    assert [e["kind"] for e in events] == ["whisper", "whisper", "items_identified", "afk"]
    assert [e.get("direction") for e in events[:2]] == ["To", "From"]
    assert events[2]["count"] == 7 and events[3]["afk_state"] == "OFF"


def test_class_names_are_given_in_english(tmp_path):
    assert CLASS_NAMES["Sturmweberin"] == "Stormweaver" and CLASS_NAMES["Ведьма"] == "Witch"
    body = ": " + MESSAGES["german"]["level_up"].format("Zappel", "Sturmweberin", 91)
    state = _reader(tmp_path, [body]).get_current_state()
    assert state["ascendancy_or_class"] == "Stormweaver"


@pytest.mark.parametrize("language", sorted(MESSAGES))
@pytest.mark.parametrize("channel", ["", "#", "%", "$", "&"])
def test_a_chat_message_cannot_pass_for_a_game_message(tmp_path, language, channel):
    say = MESSAGES[language]
    chat = [
        f"{channel}Troll: " + say[key].format("Mine", "Lich", 100) for key in ("level_up", "death")
    ]
    assert _reader(tmp_path, chat).get_recent_events() == []


@pytest.mark.parametrize("mark", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c"])
def test_a_chat_message_cannot_start_a_new_log_line(tmp_path, mark):
    forged = PREFIX.format(9, ": Fake (Witch) is now level 100")
    bodies = [": Mine (Witch) is now level 66", f"#Troll: hi{mark}{forged}"]
    assert _reader(tmp_path, bodies).get_current_state()["character"] == "Mine"
