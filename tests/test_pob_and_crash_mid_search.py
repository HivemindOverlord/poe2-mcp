"""
Path of Building closing in the middle of a search.

Measured with headless PoB and a real build: every search tool lost the open build
without saving it, two did not say so, and pob_attribute_damage kept calling the closed
PoB for each remaining part and then printed a normal-looking table.
"""

import asyncio

import pytest
from test_pob_attribution import SYNTH_XML, FakePoB

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import live_build, open_build
from src.pob.attribution import run_attribution
from src.pob.client import PoBConnectionError
from src.pob.open_build import BuildNotPutBack, KeptBuild

GONE = "Path of Building does not answer on port 49085"


class ClosingPoB(FakePoB):
    """Answers until ``loads_left`` builds are loaded, then is gone."""

    def __init__(self, loads_left):
        super().__init__()
        self.loads_left = loads_left
        self.calls_when_gone = 0

    def load_build(self, xml=None, code=None, name="MCP Build"):
        if len(self.loads) >= self.loads_left:
            self.calls_when_gone += 1
            raise PoBConnectionError(GONE)
        return super().load_build(xml=xml, code=code, name=name)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(open_build, "SEARCH_DIR", tmp_path / "search")
    monkeypatch.setattr(live_build, "REPLACED_DIR", tmp_path / "replaced")
    return tmp_path / "search"


def _copies(folder):
    return list(folder.glob("*.xml")) if folder.exists() else []


def test_the_build_survives_pob_closing_during_a_search(folder):
    pob = ClosingPoB(loads_left=3)
    with pytest.raises(BuildNotPutBack) as error:
        run_attribution(pob)
    (copy,) = _copies(folder)
    assert copy.read_text(encoding="utf-8") == SYNTH_XML
    assert GONE in str(error.value) and str(copy) in str(error.value)
    assert "pob_load_build" in str(error.value)
    assert pob.calls_when_gone == 6  # five failures in a row, then one try to put it back


def test_the_copy_exists_while_the_search_runs_and_goes_afterwards(folder):
    seen = []

    class Watching(FakePoB):
        def load_build(self, **kwargs):
            seen.append(len(_copies(folder)))
            return super().load_build(**kwargs)

    report = run_attribution(Watching())
    assert report["restored"] is True and set(seen) == {1}
    assert _copies(folder) == []


def test_a_finished_search_says_where_the_build_is(folder):
    pob = ClosingPoB(loads_left=0)
    with KeptBuild(pob, SYNTH_XML, "Mine") as kept:
        pass
    assert kept.result["restored"] is False
    assert str(_copies(folder)[0]) in kept.result["restore_error"]


def test_a_search_error_stays_as_it_is_when_the_build_is_back(folder):
    with pytest.raises(ValueError, match="^no DPS$"):
        with KeptBuild(FakePoB(), SYNTH_XML, "Mine"):
            raise ValueError("no DPS")
    assert _copies(folder) == []


def test_a_full_disk_does_not_stop_the_search(monkeypatch):
    def full(*args, **kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(open_build, "write_copy", full)
    assert run_attribution(FakePoB())["restored"] is True


def _load(client=None, **arguments):
    server = PoE2BuildOptimizerMCP()
    server._get_pob_client = lambda *args: client
    return asyncio.run(server.handle_call_tool("pob_load_build", arguments))[0].text


def test_the_named_file_can_be_loaded(tmp_path, monkeypatch):
    loaded = []
    monkeypatch.setattr(
        live_build, "load_and_check", lambda client, xml, name: loaded.append(xml) or "Loaded"
    )
    xml = '<PathOfBuilding2><Build level="90"/></PathOfBuilding2>'
    file = open_build.write_copy(xml, "Mine", tmp_path)
    assert _load(pob_file_path=str(file)) == "Loaded" and loaded == [xml]


def test_a_file_that_is_no_build_is_refused_without_showing_it(tmp_path):
    other_file = tmp_path / "settings.ini"
    other_file.write_text("colour=only-in-this-file", encoding="utf-8")
    text = _load(pob_file_path=str(other_file))
    assert text.startswith("Not loaded, PoB is unchanged.") and "only-in-this-file" not in text
    assert "File not found" in _load(pob_file_path=str(tmp_path / "missing.xml"))


def test_status_names_a_build_that_was_not_put_back(folder):
    lines = PoE2BuildOptimizerMCP._left_over_build_lines
    assert lines() == []
    copy = open_build.write_copy(SYNTH_XML, "Mine", folder)
    assert str(copy) in lines()[0]
