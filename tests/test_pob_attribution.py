"""
Offline tests for pob_attribute_damage (src/pob/attribution.py) and the bridge
main-skill fixes in the PoB addon.

Everything here uses a small synthetic build and a fake PoB client whose
"calculation" reads the loaded XML, so no Path of Building is needed. The Lua
tests run commands.lua under lupa against a stub build object (skipped when
lupa is not installed).
"""

from __future__ import annotations

import base64
import re
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pob import attribution  # noqa: E402
from src.pob.client import PoBClient, PoBCommandError  # noqa: E402

COMMANDS_LUA = PROJECT_ROOT / "pob_addon" / "src" / "Addons" / "MCPBridge" / "commands.lua"

# ---------------------------------------------------------------------------
# Synthetic build: two copies of one unique in the main weapon set, a swap
# weapon, a ring that makes Low Life permanent, a body armour that grants a
# skill, a tree jewel, a keystone and an ascendancy notable with a dependent.
# ---------------------------------------------------------------------------

SYNTH_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build level="90" className="Mercenary" ascendClassName="Witchhunter" mainSocketGroup="2">
    <PlayerStat stat="CombinedDPS" value="1234"/>
  </Build>
  <Tree activeSpec="1">
    <Spec nodes="100,200,250,300,400">
      <Sockets>
        <Socket nodeId="400" itemId="6"/>
      </Sockets>
    </Spec>
  </Tree>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true" slot="Weapon 1" source="Default Attack" set1="true" set2="false" set3="false">
        <Gem nameSpec="Synthetic Slash" enabled="true"/>
      </Skill>
      <Skill enabled="true" set1="true" set2="false" set3="false">
        <Gem nameSpec="Test Strike" enabled="true"/>
        <Gem nameSpec="Wide Area Support" enabled="true"/>
        <Gem nameSpec="Brutal Support" enabled="true"/>
        <Gem nameSpec="Disabled Support" enabled="false"/>
        <Gem nameSpec="Clumsy Support" enabled="true"/>
      </Skill>
      <Skill enabled="true" slot="Body Armour" source="Item:3:Test Robe, Plain Robe" set1="true" set2="true" set3="false">
        <Gem nameSpec="Granted Bolt" enabled="true"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Items activeItemSet="1" weaponSet="1">
    <Item id="1">
Rarity: UNIQUE
Synthetic Fang
Test Dagger
Unique ID: aaa
Adds 1 to 2 Physical Damage
    </Item>
    <Item id="2">
Rarity: UNIQUE
Synthetic Fang
Test Dagger
Unique ID: bbb
Adds 1 to 2 Physical Damage
    </Item>
    <Item id="3">
Rarity: UNIQUE
Test Robe
Plain Robe
Grants Skill: Granted Bolt
    </Item>
    <Item id="4">
Rarity: RARE
Doom Loop
Iron Ring
You count as on Low Life
    </Item>
    <Item id="5">
Rarity: UNIQUE
Swap Stick
Test Wand
    </Item>
    <Item id="6">
Rarity: UNIQUE
Test Gem Jewel
Ruby
    </Item>
    <ItemSet id="1">
      <Slot name="Weapon 1" itemId="1"/>
      <Slot name="Weapon 2" itemId="2"/>
      <Slot name="Weapon 1 Swap" itemId="5"/>
      <Slot name="Body Armour" itemId="3"/>
      <Slot name="Ring 1" itemId="4"/>
      <Slot name="Ring 2" itemId="0"/>
    </ItemSet>
  </Items>
  <Config activeConfigSet="1">
    <ConfigSet id="1">
      <Input name="conditionLowLife" boolean="true"/>
      <Input name="conditionEnemyIgnited" boolean="true"/>
      <Input name="multiplierRage" number="20"/>
      <Input name="skill_number" number="2"/>
    </ConfigSet>
  </Config>
</PathOfBuilding2>
"""

TREE_NODES = [
    {"id": 100, "name": "MERCENARY", "type": "ClassStart", "depends": []},
    {
        "id": 200,
        "name": "Synthetic Ascendancy Notable",
        "isNotable": True,
        "ascendancyName": "Witchhunter",
        "depends": [250],
        "stats": ["10% more Damage"],
    },
    {"id": 250, "name": "Hanging Small", "ascendancyName": "Witchhunter", "depends": []},
    {"id": 300, "name": "Synthetic Keystone", "isKeystone": True, "depends": []},
    {"id": 400, "name": "Jewel Socket", "type": "Socket", "depends": []},
]


def support_tags(name: str) -> set:
    return {"support", "area"} if "Area" in name else {"support"}


# ---------------------------------------------------------------------------
# Fake PoB client: the "calculation" reads the currently loaded XML.
# ---------------------------------------------------------------------------


class FakePoB:
    """Mimics PoBClient for attribution. DPS/EHP follow simple synthetic rules."""

    def __init__(self, xml_text: str = SYNTH_XML, main_skill_cmd: bool = False):
        self.current_xml = xml_text
        self.current_name = "Player Build"
        self.loads = []  # (name, xml)
        self.main_skill_cmd = main_skill_cmd
        self.loads_seen = 0

    # bridge calls -------------------------------------------------------
    def ping(self):
        return {"status": "ok", "build_loaded": True, "build_name": self.current_name}

    def get_build(self, fmt="xml"):
        return {"xml": self.current_xml, "name": self.current_name}

    def load_build(self, xml=None, code=None, name="MCP Build"):
        self.current_xml, self.current_name = xml, name
        self.loads.append((name, xml))
        self.loads_seen += 1
        return {"success": True}

    def get_output(self, keys=None):
        root = ET.fromstring(self.current_xml)
        slots = {
            s.get("name"): s.get("itemId")
            for s in root.find("Items").find("ItemSet").findall("Slot")
        }
        gems = {
            g.get("nameSpec"): g.get("enabled") != "false" for g in root.find("Skills").iter("Gem")
        }
        nodes = set((root.find("Tree").find("Spec").get("nodes") or "").split(","))
        socket = root.find("Tree").find("Spec").find("Sockets").find("Socket").get("itemId")
        inputs = {i.get("name") for i in root.find("Config").iter("Input")}
        dps = 1000.0
        # Either copy of the unique gives the same bonus (it does not stack).
        if slots.get("Weapon 1") == "1" or slots.get("Weapon 2") == "2":
            dps *= 2.0
        if gems.get("Brutal Support"):
            dps *= 1.5
        if gems.get("Clumsy Support"):
            dps *= 0.8  # removing it RAISES DPS
        if "conditionEnemyIgnited" in inputs:
            dps *= 1.25
        if socket == "6":
            dps *= 1.1
        if "200" in nodes:
            dps *= 1.2
        if not gems.get("Test Strike"):
            dps = 0.0
        # Low Life on config means low EHP; the ring makes it permanent anyway.
        ehp = 3000.0 if "conditionLowLife" in inputs else 9000.0
        if "300" in nodes:
            ehp *= 1.5
        # First load of any build reads 1% low (the effect the second-load baseline fixes).
        if self.loads_seen == 1:
            dps *= 0.99
        return {
            "CombinedDPS": dps,
            "TotalDPS": dps,
            "AverageDamage": dps / 2,
            "TotalDotDPS": 0.0,
            "Life": 2000.0,
            "EnergyShield": 0.0,
            "TotalEHP": ehp,
        }

    def get_main_skill(self):
        if not self.main_skill_cmd:
            raise PoBCommandError("Method not found: get_main_skill")
        return {"main_socket_group": 3, "skill_name": "Test Strike", "show_average": False}

    def get_skills(self):
        # PoB's live list differs from the XML: an item-granted group was inserted
        # before the main group, so the live main index is 3, not the XML's 2.
        return {"mainSocketGroup": 3, "skillGroups": []}

    def get_skill_parts(self, group_index=None):
        assert group_index == 3, "must use PoB's live mainSocketGroup, not the XML index"
        return {"group": 3, "skills": [{"index": 1, "name": "Test Strike", "is_main": True}]}

    def get_passive_tree(self):
        return {"nodes": TREE_NODES}


# ---------------------------------------------------------------------------
# Decoding / profiling
# ---------------------------------------------------------------------------


def test_decode_pob_code_roundtrip():
    code = base64.urlsafe_b64encode(zlib.compress(SYNTH_XML.encode())).decode().rstrip("=")
    assert attribution.decode_pob_code(code) == SYNTH_XML


def test_decode_pob_code_rejects_garbage():
    with pytest.raises(ValueError):
        attribution.decode_pob_code("not-a-build")


def test_profile_groups_copies_and_finds_granted_skills():
    prof = attribution.profile_build(SYNTH_XML)
    labels = {g.label: g for g in prof.equipped}
    fang = labels["Synthetic Fang"]
    assert fang.slots == ["Weapon 1", "Weapon 2"]
    assert labels["Test Robe"].grants == ["Granted Bolt"]
    jewel = labels["Test Gem Jewel"]
    assert jewel.kind == "jewel" and jewel.socket_nodes == ["400"]
    assert "Swap Stick" in labels  # weapon swap slots are included
    assert prof.xml_main_group == 2


def test_slot_weapon_sets():
    assert attribution.slot_weapon_set("Weapon 1") == 1
    assert attribution.slot_weapon_set("Weapon 2 Swap") == 2
    assert attribution.slot_weapon_set("Weapon 1 Set 3") == 3
    assert attribution.slot_weapon_set("Ring 1") is None


def test_permanent_conditions_player_side_only():
    keep = attribution.permanent_conditions(
        [
            "{crafted}You are considered on Low Life while at 75% of maximum Life or below instead",
            "Enemies in your Presence count as being on Low Life",
            "Targets you Fully Armour Break count as on Full Life",
            "You count as on Full Mana while at 90% of maximum Mana or above",
        ]
    )
    assert set(keep) == {"conditionLowLife", "conditionFullMana"}
    assert keep["conditionLowLife"].startswith("You are considered on Low Life")


def test_weapon_set_read_from_active_item_set():
    # PoB loads the selected weapon set from the active <ItemSet>, not <Items>.
    xml = SYNTH_XML.replace('<ItemSet id="1">', '<ItemSet id="1" weaponSet="2">')
    assert attribution.profile_build(xml).selected_weapon_set == 2
    legacy = ET.fromstring('<ItemSet id="1" useSecondWeaponSet="true"/>')
    assert attribution._load_weapon_set(legacy) == 2
    assert attribution._load_weapon_set(ET.fromstring("<ItemSet/>")) == 1


def test_group_weapon_sets_legacy_set3():
    sets = attribution._group_weapon_sets
    assert sets(ET.fromstring('<Skill set1="true" set2="false"/>')) == [True, False, False]
    assert sets(ET.fromstring('<Skill set1="true" set2="true"/>')) == [True, True, True]
    assert sets(ET.fromstring('<Skill set1="false" set2="true" set3="true"/>')) == [
        False,
        True,
        True,
    ]


def test_average_hit_source_fixed_by_first_measurement():
    class Client:
        def __init__(self):
            self.outputs = [
                {"AverageHit": 100.0, "AverageDamage": 80.0},
                {"AverageHit": None, "AverageDamage": 40.0},
            ]
            self.name = None

        def load_build(self, xml=None, name=None):
            self.name = name

        def ping(self):
            return {"build_name": self.name}

        def get_output(self, keys=None):
            return self.outputs.pop(0)

    m = attribution.LiveMeasurer(Client(), poll=0)
    assert m.measure("<x/>")["AverageHit"] == 100.0
    # A later load without AverageHit must not switch to AverageDamage mid-run.
    assert m.measure("<x/>")["AverageHit"] is None
    assert m.average_hit_from_damage is False


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def _plan(**kw):
    return attribution.plan_variants(
        SYNTH_XML, tree_nodes=TREE_NODES, live_skill_name="Test Strike", tags_for=support_tags, **kw
    )


def _by_label(variants):
    return {v.label: v for v in variants}


def test_neutral_config_keeps_condition_items_make_permanent():
    variants, info = _plan()
    assert info["neutral_config"]["kept_permanent"] == {
        "conditionLowLife": "You count as on Low Life"
    }
    neutral = next(v for v in variants if v.kind == "config")
    root = ET.fromstring(attribution.apply_variant(SYNTH_XML, neutral))
    names = {i.get("name") for i in root.iter("Input")}
    assert "conditionLowLife" in names and "skill_number" in names
    assert "conditionEnemyIgnited" not in names and "multiplierRage" not in names


def test_gem_variants_skip_disabled_and_label_area_supports():
    variants, _ = _plan()
    gems = [v for v in variants if v.kind == "gem"]
    labels = [v.label for v in gems]
    assert "Disabled Support" not in labels
    area = _by_label(gems)["Wide Area Support"]
    assert area.meta.get("unmeasured") and "single-target DPS" in area.notes[0]
    assert not _by_label(gems)["Brutal Support"].meta.get("unmeasured")


def test_copies_removed_together_and_jewel_by_socket():
    variants, _ = _plan()
    v = _by_label(variants)
    both = v["2x Synthetic Fang"]
    root = ET.fromstring(attribution.apply_variant(SYNTH_XML, both))
    slots = {s.get("name"): s.get("itemId") for s in root.iter("Slot")}
    assert slots["Weapon 1"] == "0" and slots["Weapon 2"] == "0"

    jewel = next(x for x in variants if x.kind == "jewel")
    root = ET.fromstring(attribution.apply_variant(SYNTH_XML, jewel))
    spec = root.find("Tree").find("Spec")
    assert spec.find("Sockets").find("Socket").get("itemId") == "0"
    assert "400" in spec.get("nodes").split(",")  # socket node stays allocated


def test_swap_weapon_labelled_inactive_set():
    variants, info = _plan()
    swap = _by_label(variants)["Weapon 1 Swap: Swap Stick"]
    assert info["weapon_set"] == 1
    assert swap.meta["inactive_weapon_set"] and "0 DPS is expected" in swap.notes[0]


def test_node_removal_includes_dependents_and_skips_sockets():
    variants, _ = _plan()
    asc = _by_label(variants)["Synthetic Ascendancy Notable"]
    assert asc.kind == "ascendancy" and asc.meta["dependents"] == ["250"]
    root = ET.fromstring(attribution.apply_variant(SYNTH_XML, asc))
    assert root.find("Tree").find("Spec").get("nodes").split(",") == ["100", "300", "400"]
    assert "Hanging Small" in asc.notes[0]
    kinds = {v.label: v.kind for v in variants}
    assert kinds["Synthetic Keystone"] == "keystone"
    assert "Jewel Socket" not in kinds


def test_granted_main_skill_removed_through_source():
    xml = SYNTH_XML.replace('mainSocketGroup="2"', 'mainSocketGroup="3"')
    variants, _ = attribution.plan_variants(xml, tree_nodes=TREE_NODES, tags_for=support_tags)
    assert not any(v.kind == "gem" and "Granted Bolt" in v.label for v in variants)
    robe = _by_label(variants)["Body Armour: Test Robe"]
    assert robe.meta["grants"] == ["Granted Bolt"]


def test_resolve_main_group_follows_live_skill_name():
    prof = attribution.profile_build(
        SYNTH_XML.replace('mainSocketGroup="2"', 'mainSocketGroup="1"')
    )
    idx, warning = attribution.resolve_main_group(prof, "Test Strike")
    assert idx == 2 and "XML group 2" in warning
    idx, warning = attribution.resolve_main_group(prof, "Support-Granted Explosion")
    assert idx == 1 and "created by another gem" in warning


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------


def test_describe_dps_flags_average_hit_skills():
    avg = attribution.describe_dps(
        {"CombinedDPS": 81029.0, "TotalDPS": 0, "AverageDamage": 81029.0}
    )
    assert avg["kind"] == "average_hit" and "AVERAGE HIT" in avg["meaning"]
    dot = attribution.describe_dps({"CombinedDPS": 100.0, "TotalDPS": 10.0, "TotalDotDPS": 90.0})
    assert dot["kind"] == "dot"
    assert attribution.describe_dps({"CombinedDPS": 0})["kind"] == "none"
    assert (
        attribution.describe_dps({"CombinedDPS": 5.0, "TotalDPS": 5.0}, True)["kind"]
        == "average_hit"
    )


def _run(fake, **kw):
    return attribution.run_attribution(fake, None, tags_for=support_tags, **kw)


def _row(report, label):
    return next(r for r in report["variants"] if r["label"] == label)


def test_run_uses_second_load_as_baseline_and_restores():
    fake = FakePoB()
    report = _run(fake)
    base = report["baseline"]["CombinedDPS"]
    # 1000 x2 (fang) x1.5 x0.8 x1.25 x1.1 x1.2 = 3960; the first load read 1% low.
    assert base == pytest.approx(3960.0)
    assert report["first_load"]["CombinedDPS"] == pytest.approx(3960.0 * 0.99)
    assert report["noise_floor_pct"] == pytest.approx(1.0)
    assert fake.loads[-1][0] == "Player Build" and fake.loads[-1][1] == SYNTH_XML
    assert report["restored"] is True


def test_run_measures_copies_negative_losses_and_neutral_config():
    report = _run(FakePoB())
    assert _row(report, "2x Synthetic Fang")["loss_pct"]["CombinedDPS"] == pytest.approx(50.0)
    clumsy = _row(report, "Clumsy Support")
    assert clumsy["loss_pct"]["CombinedDPS"] == pytest.approx(-25.0)
    assert any("costs you DPS" in n for n in clumsy["notes"])
    neutral = _row(report, "neutral config (favourable conditions off)")
    # EHP unchanged: conditionLowLife was kept because the ring makes it permanent.
    assert neutral["loss_pct"]["TotalEHP"] == pytest.approx(0.0)
    assert neutral["loss_pct"]["CombinedDPS"] == pytest.approx(20.0)
    assert report["neutral_config_dps"] == pytest.approx(3960.0 / 1.25)


def test_run_main_skill_fallback_uses_live_group_index():
    report = _run(FakePoB(main_skill_cmd=False))
    assert report["main_skill"] == {"main_socket_group": 3, "skill_name": "Test Strike"}
    report = _run(FakePoB(main_skill_cmd=True))
    assert report["main_skill"]["skill_name"] == "Test Strike"


def test_run_given_xml_still_restores_open_build():
    fake = FakePoB(xml_text="<PathOfBuilding2><Build/></PathOfBuilding2>")
    fake.current_name = "Open Build"
    attribution.run_attribution(fake, SYNTH_XML, tags_for=support_tags)
    assert fake.loads[-1][0] == "Open Build"


def test_max_variants_caps_and_reports_skipped():
    report = _run(FakePoB(), max_variants=3)
    parts = [r for r in report["variants"] if r["kind"] != "setting"]
    assert len(parts) == 3 and report["skipped_variants"] > 0


def test_format_report_labels_everything():
    text = attribution.format_report(_run(FakePoB()))
    assert "CombinedDPS, as imported: 3,960" in text
    assert re.search(r"CombinedDPS, neutral config: 3,168 \(-20\.0% vs imported\)", text)
    assert "AverageHit" in text and "TotalDotDPS" in text
    assert "costs you DPS" in text
    assert "conditionLowLife (You count as on Low Life)" in text
    assert "The original build was reloaded." in text
    # Rows are sorted by CombinedDPS loss: the main gem first.
    first_row = [
        ln for ln in text.splitlines() if ln.startswith("| gem") or ln.startswith("| gear")
    ][0]
    assert "Test Strike" in first_row


def test_invalid_xml_raises_before_touching_pob():
    fake = FakePoB()
    with pytest.raises(ValueError):
        attribution.run_attribution(fake, "<NotABuild/>", restore=False)
    assert fake.loads == []


# ---------------------------------------------------------------------------
# PoBClient additions
# ---------------------------------------------------------------------------


def test_client_skill_parts_defaults_to_main_group(monkeypatch):
    sent = []
    client = PoBClient()
    monkeypatch.setattr(client, "_send_command", lambda m, p=None: sent.append((m, p)) or {})
    client.get_skill_parts()
    client.get_skill_parts(4)
    client.get_main_skill()
    assert sent == [
        ("get_skill_parts", {}),
        ("get_skill_parts", {"group_index": 4}),
        ("get_main_skill", None),
    ]


# ---------------------------------------------------------------------------
# MCP handler
# ---------------------------------------------------------------------------


def test_tool_registered():
    src = (PROJECT_ROOT / "src" / "mcp_server.py").read_text(encoding="utf-8")
    assert 'name="pob_attribute_damage"' in src
    assert 'elif name == "pob_attribute_damage":' in src


@pytest.mark.asyncio
async def test_handler_runs_against_fake_bridge(monkeypatch):
    from src import mcp_server
    from src.pob import client as client_mod

    fake = FakePoB()
    fake.host, fake.port = "127.0.0.1", 49085
    fake.is_connected = lambda: True
    monkeypatch.setattr(client_mod, "PoBClient", lambda *a, **k: fake)
    srv = mcp_server.PoE2BuildOptimizerMCP.__new__(mcp_server.PoE2BuildOptimizerMCP)
    srv._get_pob_client = lambda port=49085: fake
    srv._support_gem_tags = support_tags
    code = base64.urlsafe_b64encode(zlib.compress(SYNTH_XML.encode())).decode()
    out = await srv._handle_pob_attribute_damage({"code": code})
    assert "Per-part value" in out[0].text and "2x Synthetic Fang" in out[0].text


@pytest.mark.asyncio
async def test_handler_reports_unreachable_pob():
    from src import mcp_server

    class Down:
        def is_connected(self):
            return False

    srv = mcp_server.PoE2BuildOptimizerMCP.__new__(mcp_server.PoE2BuildOptimizerMCP)
    srv._get_pob_client = lambda port=49085: Down()
    out = await srv._handle_pob_attribute_damage({})
    assert "not reachable" in out[0].text


# ---------------------------------------------------------------------------
# Lua: the bridge reports PoB's live main group, not the XML index
# ---------------------------------------------------------------------------

LUA_STUB_BUILD = """
MCPConfig = { VERSION = "test" }
function ConPrintf() end
local function mkgroup(label, name, source)
  local skill = { activeEffect = { grantedEffect = { name = name, parts = {} } } }
  return { label = label, source = source, mainActiveSkill = 1, displaySkillList = { skill } }
end
local granted = { id = 250 }
local notable = { id = 200, name = "Notable", isNotable = true }
notable.depends = { notable, granted }
build = {
  buildName = "Stub",
  mainSocketGroup = 3,
  skillsTab = { socketGroupList = {
    mkgroup("one", "Shred"),
    mkgroup("granted", "Eternal Rage", "Item:7:Something"),
    mkgroup("main", "Spear of Solaris"),
  } },
  calcsTab = {
    mainOutput = { CombinedDPS = 10, AverageDamage = 10, TotalDPS = 0 },
    calcsOutput = {},
    mainEnv = { player = { mainSkill = {
      activeEffect = { grantedEffect = { name = "Spear of Solaris", id = "SpearOfSolaris" } },
      skillData = { showAverage = true },
    } } },
  },
  spec = {
    allocNodes = { [200] = notable },
    CountAllocNodes = function() return 1 end,
  },
}
"""


@pytest.fixture()
def lua():
    lupa = pytest.importorskip("lupa")
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(LUA_STUB_BUILD)
    runtime.execute(COMMANDS_LUA.read_text(encoding="utf-8"))
    return runtime


def test_lua_get_skill_parts_defaults_to_live_main_group(lua):
    result = lua.eval("MCPCommands.get_skill_parts({})")
    assert result["group"] == 3
    assert result["main_socket_group"] == 3
    assert result["main_skill_name"] == "Spear of Solaris"
    assert result["skills"][1]["name"] == "Spear of Solaris"


def test_lua_get_main_skill_reads_calculated_skill(lua):
    info = lua.eval("MCPCommands.get_main_skill({})")
    assert info["skill_name"] == "Spear of Solaris"
    assert info["main_socket_group"] == 3
    assert info["show_average"] is True
    assert info["group_label"] == "main"


def test_lua_get_calcs_labels_main_skill(lua):
    calcs = lua.eval("MCPCommands.get_calcs({})")
    assert calcs["MainSkill"] == "Spear of Solaris" and calcs["ShowAverage"] is True


def test_lua_passive_tree_reports_dependents(lua):
    tree = lua.eval("MCPCommands.get_passive_tree({})")
    node = tree["nodes"][1]
    assert list(node["depends"].values()) == [250]
