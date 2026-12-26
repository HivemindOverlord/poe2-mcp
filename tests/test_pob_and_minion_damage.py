"""Damage of summoner builds: PoB keeps it in mainOutput.Minion, the tools used to read 0.

The Lua tests run commands.lua under lupa (skipped when lupa is not installed).
"""

from pathlib import Path

import pytest

from src.optimizer.gear_upgrade import minion_dps_note
from src.pob.attribution import describe_dps

ADDON = Path(__file__).resolve().parent.parent / "pob_addon" / "src" / "Addons" / "MCPBridge"

STUB = """
MCPConfig = { VERSION = "test" }
function ConPrintf() end
local minion = { minionData = { name = "Test Wolf" }, mainSkill = { skillData = {} } }
local effect = { grantedEffect = { name = "Companion: Test Wolf", id = "Wolf" } }
build = {
  mainSocketGroup = 1,
  characterLevel = 90,
  skillsTab = { socketGroupList = { { label = "", enabled = true, gemList = {} } } },
  calcsTab = {
    mainOutput = {
      CombinedDPS = 0, TotalDPS = 0, Speed = 1.5, Life = 2000, ManaPerSecondCost = 7,
      ActiveMinionLimit = 0,
      Minion = { CombinedDPS = 5000, TotalDPS = 4000, TotalDotDPS = 1000, Speed = 2, Life = 9000 },
    },
    calcsOutput = {},
    mainEnv = { player = { mainSkill = {
      activeEffect = effect, minion = minion, skillData = { showAverage = true } } } },
  },
}
"""


@pytest.fixture()
def lua():
    lupa = pytest.importorskip("lupa")
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(STUB)
    runtime.execute((ADDON / "commands.lua").read_text(encoding="utf-8"))
    return runtime


def output(lua, *keys):
    listed = ", ".join(f'"{key}"' for key in keys)
    return dict(lua.eval(f"MCPCommands.get_output({{ keys = {{ {listed} }} }})").items())


def test_output_has_the_minions_damage_and_the_players_life_and_costs(lua):
    assert output(lua, "CombinedDPS", "TotalDotDPS", "Speed", "Life", "ManaPerSecondCost") == {
        "CombinedDPS": 5000,
        "TotalDotDPS": 1000,
        "Speed": 2,
        "Life": 2000,
        "ManaPerSecondCost": 7,
    }


def test_calcs_and_skill_dps_agree_with_it_and_name_the_minion(lua):
    calcs = dict(lua.eval("MCPCommands.get_calcs({})").items())
    assert (calcs["CombinedDPS"], calcs["Life"]) == (5000, 2000)
    assert calcs["MinionName"] == "Test Wolf"
    assert calcs["ShowAverage"] is False  # the minion's own skill decides, not the summoning gem
    assert "ActiveMinionLimit" not in calcs
    assert lua.eval("MCPCommands.get_skill_dps({}).skills[1].dps.combined") == 5000


def test_minion_limit_is_reported_when_there_is_one(lua):
    lua.execute("build.calcsTab.mainOutput.ActiveMinionLimit = 6")
    assert lua.eval("MCPCommands.get_main_skill({}).minion_limit") == 6


def test_a_skill_with_its_own_damage_keeps_it(lua):
    lua.execute("build.calcsTab.mainOutput.CombinedDPS = 300")
    assert output(lua, "CombinedDPS", "Speed") == {"CombinedDPS": 300, "Speed": 1.5}
    assert lua.eval("MCPCommands.get_main_skill({}).minion_name") is None


def test_without_a_minion_nothing_changes(lua):
    lua.execute("build.calcsTab.mainOutput.Minion = nil")
    assert output(lua, "CombinedDPS", "Speed") == {"CombinedDPS": 0, "Speed": 1.5}


def test_dps_meaning_says_whose_damage_it_is():
    out = {"CombinedDPS": 5000.0, "TotalDPS": 5000.0, "MinionName": "Test Wolf"}
    assert "ONE minion, Test Wolf, not of the character" in describe_dps(out)["meaning"]
    assert "can have 6" in describe_dps({**out, "ActiveMinionLimit": 6})["meaning"]
    assert "minion" not in describe_dps({"CombinedDPS": 5.0, "TotalDPS": 5.0})["meaning"]


def test_search_reports_carry_the_same_note():
    class Client:
        def __init__(self, **info):
            self.info = {"skill_name": "Skill", **info}

        def get_main_skill(self):
            return self.info

    assert "ONE minion, Test Wolf" in minion_dps_note(Client(minion_name="Test Wolf"))
    assert minion_dps_note(Client()) == ""
