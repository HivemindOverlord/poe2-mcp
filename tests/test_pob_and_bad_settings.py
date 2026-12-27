"""
A mistake in .env, or a variable another program set for itself, must not stop the server.

Before: DEBUG=* (common on developers' PCs), "PORT=", a typo or a .env saved as UTF-16 ended
the server while it was starting; the client only showed that the connection was closed.
"""

import asyncio

import pytest

from src import config, mcp_server
from src.config import SETTING_PROBLEMS, Settings, load_yaml_config
from src.settings_file import env_encoding


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)
    before = dict(SETTING_PROBLEMS)
    SETTING_PROBLEMS.clear()
    yield
    SETTING_PROBLEMS.clear()
    SETTING_PROBLEMS.update(before)


@pytest.fixture
def warnings(monkeypatch):
    """What config.py logs. Not caplog: other tests switch logging off for the whole process."""
    messages = []
    monkeypatch.setattr(config.logger, "warning", messages.append)
    return messages


@pytest.mark.parametrize(
    "name, value",
    [
        ("DEBUG", "*"),
        ("PORT", "tcp://10.0.0.1:80"),
        ("PORT", "abc"),
        ("ENABLE_CACHING", "ture"),
        ("REQUEST_TIMEOUT", "30s"),
        ("REQUEST_TIMEOUT", "0"),
        ("POE_API_RATE_LIMIT", "0"),
        ("DATABASE_URL", "postgres://me:hunter2@localhost/other"),
        ("DATABASE_URL", "my database"),
    ],
)
def test_a_bad_value_gives_the_default(monkeypatch, warnings, name, value):
    default = getattr(Settings(_env_file=None), name)
    monkeypatch.setenv(name, value)
    assert getattr(Settings(_env_file=None), name) == default
    assert list(SETTING_PROBLEMS) == [name]
    assert f"Setting {name} is ignored" in "".join(warnings)


def test_the_message_does_not_show_the_value(warnings):
    """An address of a database can hold a password."""
    Settings(_env_file=None, DATABASE_URL="postgres://me:hunter2@localhost/other")
    text = "".join(warnings)
    assert "DATABASE_URL" in text
    assert "hunter2" not in text + SETTING_PROBLEMS["DATABASE_URL"]


def test_a_database_folder_that_cannot_be_used_gives_the_default(tmp_path):
    (tmp_path / "file").write_text("not a folder")
    url = f"sqlite:///{(tmp_path / 'file' / 'x.db').as_posix()}"
    assert Settings(_env_file=None, DATABASE_URL=url).DATABASE_URL != url
    assert "cannot write to" in SETTING_PROBLEMS["DATABASE_URL"]


def test_good_and_empty_values(monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT", "45")
    monkeypatch.setenv("PORT", "")
    settings = Settings(_env_file=None)
    assert (settings.REQUEST_TIMEOUT, settings.PORT) == (45, 8080)
    assert SETTING_PROBLEMS == {}


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_env_file_encodings(tmp_path, encoding):
    file = tmp_path / ".env"
    file.write_bytes("REQUEST_TIMEOUT=45\n# für Jörg\nCACHE_TTL=7\n".encode(encoding))
    settings = Settings(_env_file=file, _env_file_encoding=env_encoding(file))
    assert (settings.REQUEST_TIMEOUT, settings.CACHE_TTL) == (45, 7)


def test_no_env_file(tmp_path):
    assert env_encoding(tmp_path / ".env") == "utf-8-sig"


@pytest.mark.parametrize("content", [b"a: [1\n\tb: \xff", b"- 1", b""])
def test_a_broken_yaml_file_is_ignored(tmp_path, content):
    file = tmp_path / "config.yaml"
    file.write_bytes(content)
    assert load_yaml_config(str(file)) == {}


def test_ai_switch_without_a_key_does_not_stop_the_start():
    assert Settings(_env_file=None, ENABLE_AI_INSIGHTS=True).ANTHROPIC_API_KEY is None


def test_health_check_names_the_setting(monkeypatch):
    monkeypatch.setitem(config.SETTING_PROBLEMS, "PORT", "Input should be a valid integer")
    server = mcp_server.PoE2BuildOptimizerMCP()
    text = asyncio.run(server.handle_call_tool("health_check", {}))[0].text
    assert "Setting PORT is ignored, using the default: Input should be a valid integer" in text
