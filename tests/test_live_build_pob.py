"""
pob_load_build, pob_get_passive_tree and pob_get_calcs against a fake PoB.

Found by running them over the real bridge with headless PoB: any XML counted as "Loaded",
after which PoB showed the old build's numbers under the new name and could not export; the
build that was open was lost; the tree reply was about 57,000 characters. Runs without PoB.
"""

from __future__ import annotations

import asyncio
import base64
import json
import zlib
from pathlib import Path
from typing import Any, Dict, List

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.pob import live_build
from src.pob.client import PoBConnectionError

XML = '<PathOfBuilding2><Build level="90" className="Witch"/><Items><Item id="1">x</Item></Items></PathOfBuilding2>'
CODE = base64.urlsafe_b64encode(zlib.compress(XML.encode())).decode()

NODES: List[Dict[str, Any]] = [
    {"id": 2, "name": "WITCH", "type": "ClassStart"},
    {"id": 1, "name": "WITCH", "isAscendancyStart": True, "ascendancyName": "Lich"},
    {"id": 5, "name": "Small", "stats": ["5% increased\nDamage"], "depends": [6, 7]},
    {"id": 6, "name": "Big", "isNotable": True, "stats": ["A", "B"], "depends": []},
    {"id": 7, "name": "Key", "isKeystone": True, "stats": ["C"], "depends": []},
    {"id": 8, "name": "Asc", "isNotable": True, "ascendancyName": "Lich", "stats": ["D"]},
    {"id": 9, "name": "Jewel Socket", "type": "Socket"},
]


class FakePoB:
    """Shows a queued build only after two more pings, like PoB on its next frames."""

    def __init__(self, open_name: str = "Mine", level: int = 90):
        self.name, self.xml, self.level = open_name, XML.replace("90", "77"), level
        self.queued, self.pings, self.loads = None, 0, []

    def ping(self) -> Dict[str, Any]:
        if self.queued:
            self.pings += 1
            if self.pings == 1:
                raise PoBConnectionError("Connection timed out")
            if self.pings > 2:
                (self.name, self.xml), self.queued = self.queued, None
        return {"status": "ok", "build_name": self.name}

    def get_build(self, fmt: str = "xml") -> Dict[str, Any]:
        return {"xml": self.xml, "name": self.name}

    def load_build(self, xml=None, code=None, name="x") -> Dict[str, Any]:
        self.loads.append(name)
        self.queued, self.pings = (name, xml), 0
        return {"success": True}

    def get_calcs(self) -> Dict[str, Any]:
        assert not self.queued, "read before PoB finished loading"
        return {
            "level": self.level,
            "class": "Witch",
            "MainSkill": "Comet",
            "CombinedDPS": 1234.5678,
            "SpellSuppressionChance": 0,
            "EnergyShieldRegen": 0,
        }

    def get_output(self, keys=None) -> Dict[str, Any]:
        return {k: 7 for k in keys if k != "Ward"}

    def get_passive_tree(self) -> Dict[str, Any]:
        return {"class": "Witch", "ascendancy": "Lich", "totalPoints": 5, "nodes": NODES}


@pytest.fixture
def call(tmp_path: Path, monkeypatch):
    """call(tool, fake, **args) -> reply text of the real handler."""
    monkeypatch.setattr(live_build, "REPLACED_DIR", tmp_path)
    server = PoE2BuildOptimizerMCP()

    def run(tool: str, fake: FakePoB, **args: Any) -> str:
        monkeypatch.setattr(server, "_get_pob_client", lambda *a, **k: fake)
        return asyncio.run(getattr(server, f"_handle_{tool}")(args))[0].text

    yield run
    asyncio.run(server.cleanup())


@pytest.mark.parametrize(
    "args, reason",
    [
        ({"xml": "<html><body>x</body></html>"}, "not a Path of Building"),
        ({"xml": "<PathOfBuilding2/>"}, "not a Path of Building"),
        ({"xml": "just words"}, "not a complete PoB build code"),
        ({"xml": XML[:-20]}, "damaged"),
        ({"xml": XML.replace("PathOfBuilding2", "PathOfBuilding")}, "Path of Exile 1"),
        ({"code": CODE[: len(CODE) // 2]}, "not a complete PoB build code"),
        ({"code": "https://pobb.in/abc"}, "a link"),
    ],
)
def test_bad_build_never_reaches_pob(call, args, reason):
    fake = FakePoB()
    text = call("pob_load_build", fake, **args)
    assert text.startswith("Not loaded, PoB is unchanged.") and reason in text
    assert fake.loads == []


@pytest.mark.parametrize(
    "args", [{"code": CODE}, {"xml": XML}, {"xml": CODE}, {"code": f" {CODE[:40]}\n {CODE[40:]}\n"}]
)
def test_load_waits_and_reports_what_pob_shows(call, args):
    fake = FakePoB()
    text = call("pob_load_build", fake, name="New", **args)
    assert "Loaded 'New'" in text and "level 90 Witch, main skill Comet" in text
    assert "1,235" in text and "Warning" not in text
    assert fake.xml == XML


def test_open_build_is_saved_first(call, tmp_path):
    text = call("pob_load_build", FakePoB(), code=CODE)
    (saved,) = tmp_path.glob("*.xml")
    assert 'level="77"' in saved.read_text(encoding="utf-8")
    assert str(saved) in text and "'Mine'" in text


def test_only_newest_replaced_builds_are_kept(tmp_path):
    for _ in range(live_build.KEEP_REPLACED + 3):
        last = live_build.save_open_build(FakePoB(), tmp_path)
    files = sorted(tmp_path.glob("*.xml"))
    assert len(files) == live_build.KEEP_REPLACED and files[-1] == last


def test_empty_open_build_is_not_saved(tmp_path):
    fake = FakePoB()
    fake.xml = "<PathOfBuilding2><Build/></PathOfBuilding2>"
    assert live_build.save_open_build(fake, tmp_path) is None


def test_same_or_empty_name_is_still_recognised(call):
    fake = FakePoB(open_name="MCP Build")
    assert "Loaded 'MCP Build (2)'" in call("pob_load_build", fake, code=CODE, name="")


def test_wrong_level_is_flagged(call):
    assert "file says level 90" in call("pob_load_build", FakePoB(level=1), code=CODE)


def test_load_that_never_finishes_is_an_error(tmp_path):
    fake = FakePoB()
    fake.load_build = lambda **k: {"success": True}
    with pytest.raises(TimeoutError, match="did not show the build"):
        live_build.load_and_check(fake, XML, "New", timeout=0.3, folder=tmp_path)


def test_tree_is_one_line_per_node(call):
    lines = call("pob_get_passive_tree", FakePoB()).splitlines()
    nodes = [x for x in lines if x.startswith("- ")]
    assert nodes == [
        "- 7 Key: C",
        "- 8 Asc: D",
        "- 6 Big: A; B",
        "- 9 Jewel Socket",
        "- 5 Small: 5% increased Damage",
    ]
    assert "5 points" in lines[0]


def test_calcs_show_poe2_defences(call):
    text = call("pob_get_calcs", FakePoB())
    stats = json.loads(text[text.index("{") :])
    assert stats["DeflectChance"] == 7 and stats["SpiritUnreserved"] == 7
    assert "Ward" not in stats and "SpellSuppressionChance" not in stats
    assert stats["CombinedDPS"] == 1234.57
