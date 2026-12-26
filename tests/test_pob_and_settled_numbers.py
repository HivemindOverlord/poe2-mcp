"""Numbers are read only after PoB calculated the new build a second time.

PoB's first calculation after a build switch can keep values of the previous
build. The stand-in below does the same: right after a load it reports a stale
DPS until it is told to recalculate. All data here is invented.
"""

import asyncio

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import attribution, live_build
from src.pob.client import PoBCommandError, PoBConnectionError, settle_numbers

XML = '<PathOfBuilding2><Build level="90" className="Witch"/></PathOfBuilding2>'


class SwitchingPoB:
    """PoB whose first numbers after a load are 3% off."""

    def __init__(self, old_addon: bool = False):
        self.name, self.stale, self.old_addon = "Before", True, old_addon

    def ping(self):
        return {"build_name": self.name, "build_loaded": True}

    def get_build(self, format="xml"):
        return {"xml": XML, "name": self.name}

    def load_build(self, xml=None, code=None, name="x"):
        self.name, self.stale = name, True

    def recalculate(self):
        if self.old_addon:
            raise PoBCommandError("Unknown command: recalculate")
        self.stale = False

    def _dps(self):
        return 970.0 if self.stale else 1000.0

    def get_calcs(self):
        return {"level": 90, "class": "Witch", "MainSkill": "Comet", "CombinedDPS": self._dps()}

    def get_output(self, keys=None):
        return {k: self._dps() for k in keys or ["CombinedDPS"]}

    def get_main_skill(self):
        return {"skill_name": "Comet", "main_socket_group": 1}


def test_load_reports_settled_dps(tmp_path):
    text = live_build.load_and_check(SwitchingPoB(), XML, "New", folder=tmp_path)
    assert "CombinedDPS 1,000" in text


def test_comparisons_measure_settled_dps():
    measurer = attribution.LiveMeasurer(SwitchingPoB(), poll=0)
    assert [measurer.measure(XML)["CombinedDPS"] for _ in range(2)] == [1000.0, 1000.0]


def test_calcs_tool_settles_a_build_switched_in_pob(monkeypatch):
    server = PoE2BuildOptimizerMCP()
    monkeypatch.setattr(server, "_get_pob_client", lambda *a, **k: SwitchingPoB())
    text = asyncio.run(server._handle_pob_get_calcs({}))[0].text
    assert '"CombinedDPS": 1000.0' in text


@pytest.mark.parametrize("client", [SwitchingPoB(old_addon=True), object()])
def test_addon_without_the_command_still_works(client):
    settle_numbers(client)


def test_lost_connection_is_not_hidden():
    """Otherwise the caller would wait for a second timeout on the next read."""

    class Gone:
        def recalculate(self):
            raise PoBConnectionError("no answer")

    with pytest.raises(PoBConnectionError):
        settle_numbers(Gone())


def test_old_addon_still_reports_a_load(tmp_path):
    text = live_build.load_and_check(SwitchingPoB(old_addon=True), XML, "New", folder=tmp_path)
    assert "CombinedDPS 970" in text
