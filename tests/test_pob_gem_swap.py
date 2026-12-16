"""Bridge gem swaps keep per-gem state (addon 1.3.0).

Runs commands.lua under lupa (skipped when lupa is not installed) against a stub
build whose ProcessSocketGroup resolves gems by name, like PoB does.

Why: set_group_gems used to rebuild every gem from its name alone, so a gem's
chosen stat set (Essence Drain's DoT set is index 2), its corruption level and
item-granted actives were lost; live, Essence Drain fell from 634k to 150k DPS.
"""

from pathlib import Path

import pytest

from src.pob.client import PoBClient

COMMANDS_LUA = (
    Path(__file__).resolve().parent.parent
    / "pob_addon"
    / "src"
    / "Addons"
    / "MCPBridge"
    / "commands.lua"
)

LUA_STUB = """
MCPConfig = { VERSION = "test" }
function ConPrintf() end
GEM_DATA = {
  ["Essence Drain"] = { grantedEffect = { name = "Essence Drain", support = false } },
  ["Chain III"] = { grantedEffect = { name = "Chain III", support = true } },
  ["Acrimony"] = { grantedEffect = { name = "Acrimony", support = true } },
  ["Swift Affliction II"] = { grantedEffect = { name = "Swift Affliction II", support = true } },
}
local function stubGroup(gems)
  return { label = "", gemList = gems }
end
build = {
  calcsTab = { mainOutput = {} },
  skillsTab = {
    socketGroupList = {
      stubGroup({
        { nameSpec = "Essence Drain", level = 20, quality = 20, corrupted = true, corruptLevel = 1,
          statSet = { EssenceDrainPlayer = 2 }, gemData = GEM_DATA["Essence Drain"] },
        { nameSpec = "Chain III", level = 1, quality = 0, gemData = GEM_DATA["Chain III"] },
      }),
      -- an item-granted skill: no gem data, only the granted effect
      stubGroup({
        { nameSpec = "", skillId = "DaggerStabPlayer",
          grantedEffect = { name = "Dagger Stab", support = false } },
        { nameSpec = "Acrimony", level = 1, quality = 0, gemData = GEM_DATA["Acrimony"] },
      }),
    },
  },
}
function build.skillsTab:ProcessSocketGroup(group)
  for _, gem in ipairs(group.gemList) do
    if gem.nameSpec and GEM_DATA[gem.nameSpec] then gem.gemData = GEM_DATA[gem.nameSpec] end
  end
end
"""


@pytest.fixture()
def lua():
    lupa = pytest.importorskip("lupa")
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(LUA_STUB)
    runtime.execute(COMMANDS_LUA.read_text(encoding="utf-8"))
    return runtime


def _gem(lua, group, n):
    return lua.eval(f"build.skillsTab.socketGroupList[{group}].gemList[{n}]")


def test_set_group_gems_keeps_stat_set_and_corruption(lua):
    lua.execute(
        "MCPCommands.set_group_gems({ index = 1, gems = {"
        ' { name = "Essence Drain", level = 20, quality = 20 },'
        ' { name = "Acrimony", level = 1 } } })'
    )
    ed = _gem(lua, 1, 1)
    assert ed["statSet"]["EssenceDrainPlayer"] == 2
    assert ed["corruptLevel"] == 1 and ed["corrupted"] is True
    assert _gem(lua, 1, 2)["nameSpec"] == "Acrimony"


def test_set_group_gems_keep_state_false_resets(lua):
    lua.execute(
        "MCPCommands.set_group_gems({ index = 1, keep_state = false, gems = {"
        ' { name = "Essence Drain", level = 20 } } })'
    )
    ed = _gem(lua, 1, 1)
    assert ed["statSet"] is None and ed["corruptLevel"] is None


def test_set_group_gems_explicit_corrupt_level(lua):
    lua.execute(
        "MCPCommands.set_group_gems({ index = 1, gems = {"
        ' { name = "Essence Drain", level = 20, corrupt_level = 2 } } })'
    )
    assert _gem(lua, 1, 1)["corruptLevel"] == 2


def test_set_group_supports_keeps_item_granted_active(lua):
    result = lua.eval(
        "MCPCommands.set_group_supports({ index = 2, supports = {"
        ' { name = "Swift Affliction II", level = 1 },'
        ' { name = "Chain III", level = 1 } } })'
    )
    assert result["success"] is True
    assert _gem(lua, 2, 1)["skillId"] == "DaggerStabPlayer"
    names = [_gem(lua, 2, n)["nameSpec"] for n in (2, 3)]
    assert names == ["Swift Affliction II", "Chain III"]
    assert lua.eval("#build.skillsTab.socketGroupList[2].gemList") == 3
    gems = result["gems"]
    assert gems[1]["support"] is False and gems[2]["support"] is True


def test_set_group_supports_keeps_actives_state(lua):
    lua.execute("MCPCommands.set_group_supports({ index = 1, supports = {} })")
    assert lua.eval("#build.skillsTab.socketGroupList[1].gemList") == 1
    assert _gem(lua, 1, 1)["statSet"]["EssenceDrainPlayer"] == 2


def test_set_group_supports_rejects_bad_group(lua):
    result, err = lua.eval("MCPCommands.set_group_supports({ index = 9, supports = {} })")
    assert result is None and "Invalid group index" in err


def test_client_set_group_supports_sends_command(monkeypatch):
    sent = {}
    client = PoBClient.__new__(PoBClient)
    monkeypatch.setattr(
        client, "_send_command", lambda method, params=None: sent.update(m=method, p=params) or {}
    )
    client.set_group_supports(3, [{"name": "Chain III", "level": 1, "quality": 0}])
    assert sent["m"] == "set_group_supports"
    assert sent["p"] == {"index": 3, "supports": [{"name": "Chain III", "level": 1, "quality": 0}]}


def test_set_group_supports_drops_unresolved_gems(lua):
    # An unknown support name resolves to nothing (no gem data, no granted effect).
    # It must not survive into the next swap as if it were an active gem.
    for name in ("Not A Real Support", "Another Unknown"):
        result = lua.eval(
            f'MCPCommands.set_group_supports({{ index = 1, supports = {{ {{ name = "{name}" }} }} }})'
        )
        assert [g["valid"] for g in result["gems"].values()] == [True, False]
    lua.execute(
        'MCPCommands.set_group_supports({ index = 1, supports = { { name = "Acrimony" } } })'
    )
    names = [_gem(lua, 1, n)["nameSpec"] for n in (1, 2)]
    assert names == ["Essence Drain", "Acrimony"]
    assert lua.eval("#build.skillsTab.socketGroupList[1].gemList") == 2
