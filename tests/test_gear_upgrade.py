"""
Tests for src/optimizer/gear_upgrade.py (best item for one gear slot).

Everything runs without PoB: small fake Data/ files (Uniques, ModItem, Bases)
in tmp_path and a fake PoBClient whose outputs come from the item text in the
loaded build. The live test starts its own headless PoB on port 49200+ and is
skipped unless POE2_MCP_RUN_HEADLESS=1 and POE2_MCP_GEAR_TEST_XML is set.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.optimizer import gear_upgrade as gu

# ---------------------------------------------------------------------------
# Fixtures: fake PoB data files
# ---------------------------------------------------------------------------

UNIQUES_RING = """-- Item data (c) Grinding Gear Games

return {
-- Ring
[[
Ember Band
Gold Ring
Variant: Pre 0.5.0
Variant: Current
League: Dawn of the Hunt
Requires Level 40
Implicits: 2
{variant:1}(6-15)% increased Rarity of Items found
{variant:2}(10-20)% increased Rarity of Items found
{variant:1}+(10-20) to maximum Life
{variant:2}+(50-100) to maximum Life
+(20-40) to Strength
]],[[
Simple Loop
Ring
+10 to maximum Mana
]],[[
Glass Loop
Ring
Radius: Medium
(100-200)% increased Spell Damage
50% reduced maximum Life
]],
}
"""

UNIQUES_FOCUS = """return {
[[
Twig Charm
Twig Focus
(20-40)% increased Spell Damage
]],
}
"""

UNIQUES_SHIELD = """return {
[[
Old Board
Plank Shield
+(5-10) to maximum Life
]],
}
"""

BASES_RING = """itemBases["Metadata/Items/Rings/Ring1"] = {
	name = "Gold Ring",
	type = "Ring",
	tags = { default = true, ring = true, },
	req = { },
}
itemBases["Metadata/Items/Rings/Ring2"] = {
	name = "Ring",
	type = "Ring",
	tags = { default = true, ring = true, },
	req = { },
}
"""

BASES_FOCUS = """itemBases["Metadata/Items/Armours/Focii/FourFocus1"] = {
	name = "Twig Focus",
	type = "Focus",
	quality = 20,
	tags = { armour = true, default = true, focus = true, int_armour = true, },
	req = { },
}
"""


def _mod(key: str, typ: str, line: str, level: int, group: str, keys: List[str], vals: List[int]):
    wk = ", ".join(f'"{k}"' for k in keys)
    wv = ", ".join(str(v) for v in vals)
    return (
        f'\t["{key}"] = {{ type = "{typ}", affix = "X", "{line}", statOrder = {{ 1 }}, '
        f'level = {level}, group = "{group}", weightKey = {{ {wk}, }}, weightVal = {{ {wv} }}, '
        f"modTags = {{ }}, tradeHashes = {{ }} }},"
    )


MOD_LINES = [
    _mod(
        "Spell1",
        "Prefix",
        "(10-20)% increased Spell Damage",
        1,
        "Spell",
        ["focus", "default"],
        [1, 0],
    ),
    _mod(
        "Spell2",
        "Prefix",
        "(30-40)% increased Spell Damage",
        60,
        "Spell",
        ["focus", "default"],
        [1, 0],
    ),
    _mod(
        "Spell3",
        "Prefix",
        "(90-99)% increased Spell Damage",
        90,
        "Spell",
        ["focus", "default"],
        [1, 0],
    ),
    _mod(
        "Life1",
        "Prefix",
        "+(10-19) to maximum Life",
        1,
        "Life",
        ["ring", "focus", "default"],
        [1, 1, 0],
    ),
    _mod(
        "Life2",
        "Prefix",
        "+(80-89) to maximum Life",
        70,
        "Life",
        ["ring", "focus", "default"],
        [1, 1, 0],
    ),
    _mod(
        "ES1", "Prefix", "+(30-40) to maximum Energy Shield", 50, "ES", ["focus", "default"], [1, 0]
    ),
    _mod(
        "NoFocus", "Prefix", "+(5-8) to Accuracy", 1, "Acc", ["focus", "ring", "default"], [0, 1, 0]
    ),
    _mod(
        "Cast1", "Suffix", "(10-15)% increased Cast Speed", 40, "Cast", ["focus", "default"], [1, 0]
    ),
    _mod(
        "Int1", "Suffix", "+(20-25) to Intelligence", 40, "Int", ["int_armour", "default"], [1, 0]
    ),
    _mod("Str1", "Suffix", "+(20-25) to Strength", 40, "Str", ["default"], [1]),
    _mod(
        "Res1", "Suffix", "+(20-25)% to Fire Resistance", 30, "Fire", ["default", "focus"], [1, 1]
    ),
    _mod(
        "Crit1",
        "Suffix",
        "(20-30)% increased Critical Hit Chance for Spells",
        50,
        "Crit",
        ["focus"],
        [1],
    ),
]
MOD_ITEM = "-- generated\nreturn {\n" + "\n".join(MOD_LINES) + "\n}\n"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "Data"
    (d / "Uniques").mkdir(parents=True)
    (d / "Bases").mkdir()
    (d / "Uniques" / "ring.lua").write_text(UNIQUES_RING, encoding="utf-8")
    (d / "Uniques" / "focus.lua").write_text(UNIQUES_FOCUS, encoding="utf-8")
    (d / "Uniques" / "shield.lua").write_text(UNIQUES_SHIELD, encoding="utf-8")
    (d / "Bases" / "ring.lua").write_text(BASES_RING, encoding="utf-8")
    (d / "Bases" / "focus.lua").write_text(BASES_FOCUS, encoding="utf-8")
    (d / "ModItem.lua").write_text(MOD_ITEM, encoding="utf-8")
    return d


@pytest.fixture
def data(data_dir: Path) -> gu.PoBItemData:
    return gu.PoBItemData(data_dir)


# ---------------------------------------------------------------------------
# Fixtures: build XML
# ---------------------------------------------------------------------------

FOCUS_ITEM = """
			Rarity: RARE
Damnation Star
Twig Focus
Energy Shield: 407
Unique ID: abc
Item Level: 81
Quality: 20
Sockets: S
Rune: Greater Iron Rune
LevelReq: 80
Implicits: 2
{enchant}{rune}18% increased Armour, Evasion and Energy Shield
{enchant}{rune}Bonded: +20 to maximum Life
{fractured}+1 to Level of all Spell Skills
84% increased Spell Damage
+21% to Fire Resistance
{desecrated}+77 to maximum Energy Shield
{crafted}26% increased Cast Speed
Corrupted
			"""

RING_ITEM = """
			Rarity: RARE
Miracle Knuckle
Gold Ring
Item Level: 81
Implicits: 1
13% increased Rarity of Items found
+10 to maximum Life
"""


def build_xml(slots: Dict[str, str]) -> str:
    """A minimal PoB build: one item set, the given slot -> item text."""
    items = []
    slot_els = []
    for n, (slot, text) in enumerate(slots.items(), 1):
        items.append(f'<Item id="{n}">{text}</Item>')
        slot_els.append(f'<Slot name="{slot}" itemId="{n}"/>')
    slot_els.append('<Slot name="Weapon 2 Swap" itemId="0"/>')
    return (
        '<PathOfBuilding2><Build level="90"/>'
        f'<Items activeItemSet="1">{"".join(items)}'
        f'<ItemSet id="1">{"".join(slot_els)}</ItemSet></Items>'
        "</PathOfBuilding2>"
    )


# ---------------------------------------------------------------------------
# Fake PoB client: outputs are a function of the item texts in the build
# ---------------------------------------------------------------------------


def _max_roll(line: str) -> float:
    m = re.search(r"\((-?[\d.]+)-(-?[\d.]+)\)", line)
    if m:
        return float(m.group(2))
    m = re.search(r"(-?[\d.]+)", line)
    return float(m.group(1)) if m else 0.0


def fake_outputs(xml_text: str) -> Dict[str, float]:
    """Toy calc: spell damage and cast speed scale DPS, life/ES give EHP, Glass Loop halves EHP."""
    root = ET.fromstring(xml_text)
    spell = cast = life = es = 0.0
    glass = False
    strength = 0.0
    for item in root.iter("Item"):
        for line in (item.text or "").splitlines():
            line = re.sub(r"^(\{[^}]*\})+", "", line.strip())
            if "Spell Damage" in line:
                spell += _max_roll(line)
            elif "Cast Speed" in line:
                cast += _max_roll(line)
            elif "maximum Life" in line and "reduced" not in line:
                life += _max_roll(line)
            elif "maximum Energy Shield" in line:
                es += _max_roll(line)
            elif "to Strength" in line:
                strength += _max_roll(line)
            if "Glass Loop" in line:
                glass = True
    ehp = 1000 + 10 * life + 5 * es
    return {
        "CombinedDPS": 1000 * (1 + spell / 100) * (1 + cast / 100),
        "TotalEHP": ehp * (0.5 if glass else 1.0),
        "Life": 500 + life,
        "EnergyShield": es,
        "Str": 50 + strength,
        "Dex": 50,
        "Int": 100,
        "ReqStr": 60,  # base build already 10 Str short
        "ReqDex": 0,
        "ReqInt": 0,
        "ManaPerSecondCost": 30,
        "ManaRegenRecovery": 20,
    }


class FakeClient:
    """Stands in for PoBClient: load_build records the XML, outputs come from fake_outputs."""

    def __init__(self, open_xml: Optional[str] = None, skill_group: int = 2, shift_on: str = ""):
        self.open_xml = open_xml
        self.loaded: Optional[str] = None
        self.name = "Open build"
        self.skill_group = skill_group
        self.shift_on = shift_on  # an item line that renumbers the main skill's group
        self.displayed: List[tuple] = []
        self.loads: List[str] = []

    def ping(self) -> Dict[str, Any]:
        return {"status": "ok", "build_name": self.name}

    def get_build(self, format: str = "xml") -> Dict[str, Any]:
        return {"xml": self.open_xml}

    def load_build(self, xml: Optional[str] = None, code: Optional[str] = None, name: str = ""):
        self.loaded = xml
        self.name = name
        self.loads.append(name)
        return {"success": True}

    def _group_now(self) -> int:
        if self.shift_on and self.loaded and self.shift_on in self.loaded:
            return self.skill_group + 1
        return self.skill_group

    def get_main_skill(self) -> Dict[str, Any]:
        return {"skill_name": "Frostbolt", "main_socket_group": self._group_now()}

    def get_skill_parts(self, group_index: Optional[int] = None) -> Dict[str, Any]:
        if group_index == self._group_now():
            return {"skills": [{"name": "Spellslinger"}, {"name": "Frostbolt"}]}
        if group_index is not None and group_index > 6:
            raise RuntimeError("no such group")
        return {"skills": [{"name": "Other Skill"}]}

    def set_displayed_skill(self, group_index: int, skill_index: Optional[int] = None, part=None):
        self.displayed.append((group_index, skill_index))
        return {"success": True}

    def get_output(self, keys: Optional[list] = None) -> Dict[str, Any]:
        out = fake_outputs(self.loaded)
        return {k: out.get(k) for k in keys or out}


def make_measurer(client: FakeClient) -> gu.SkillMeasurer:
    m = gu.SkillMeasurer(client)
    m.loader.poll = 0.0
    return m


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def test_parse_uniques_keeps_current_variant_and_implicits():
    uniques = gu.parse_uniques(UNIQUES_RING)
    assert [u["name"] for u in uniques] == ["Ember Band", "Simple Loop", "Glass Loop"]
    ember = uniques[0]
    assert ember["base"] == "Gold Ring"
    # Implicits: 2 counts lines of both variants; only variant 2 (current) is kept
    assert ember["implicits"] == ["(10-20)% increased Rarity of Items found"]
    assert ember["explicits"] == ["+(50-100) to maximum Life", "+(20-40) to Strength"]
    assert ember["header"] == []  # League/Requires/Variant lines dropped
    glass = uniques[2]
    assert glass["header"] == ["Radius: Medium"]


def test_parse_bases_tags_and_type():
    bases = gu.parse_bases(BASES_FOCUS)
    assert bases["Twig Focus"]["type"] == "Focus"
    assert bases["Twig Focus"]["tags"] == {"armour", "default", "focus", "int_armour"}


def test_affix_pool_best_tier_under_ilvl_and_weight_rule(data):
    pool = data.affix_pool("Twig Focus")
    # Spell3 is level 90 > 86: the level-60 tier is the best
    assert pool["Spell"]["lines"] == ["(30-40)% increased Spell Damage"]
    assert pool["Life"]["lines"] == ["+(80-89) to maximum Life"]
    # first matching weightKey decides: "focus" = 0 blocks Accuracy even though "ring" = 1
    assert "Acc" not in pool
    # tags match: int_armour -> Int suffix rolls; only "default" (0) for Str -> no
    assert "Int" in pool
    assert "Str" in pool  # Str1 weight list is just default=1
    assert pool["Cast"]["type"] == "Suffix"
    ring_pool = data.affix_pool("Gold Ring")
    assert "Acc" in ring_pool and "Spell" not in ring_pool


def test_affix_pool_unknown_base(data):
    with pytest.raises(gu.GearSearchError):
        data.affix_pool("Nonexistent Base")


def test_mod_shape_and_types(data):
    assert gu.mod_shape("{crafted}26% increased Cast Speed") == "#% increased Cast Speed"
    assert gu.mod_shape("(10-15)% increased Cast Speed") == "#% increased Cast Speed"
    types = data.mod_types()
    assert types["#% increased Cast Speed"] == "Suffix"
    assert types["#% increased Spell Damage"] == "Prefix"


def test_split_item_rare_and_magic():
    parts = gu.split_item(FOCUS_ITEM)
    assert parts.rarity == "RARE" and parts.base == "Twig Focus"
    assert parts.head == ["Quality: 20", "Sockets: S", "Rune: Greater Iron Rune"]
    assert len(parts.implicits) == 2
    assert "Corrupted" not in parts.explicits
    assert parts.explicits[0] == "{fractured}+1 to Level of all Spell Skills"
    magic = gu.split_item(
        "Rarity: MAGIC\nGlowing Twig Focus of Haste\nImplicits: 0\n10% increased Cast Speed",
        ["Twig Focus", "Focus"],
    )
    assert magic.base == "Twig Focus"
    assert gu.split_item("") is None


def test_unique_item_text_carries_runes_and_maxes_rolls():
    u = gu.parse_uniques(UNIQUES_FOCUS)[0]
    text = gu.unique_item_text(u, FOCUS_ITEM)
    lines = text.strip().splitlines()
    assert lines[:3] == ["Rarity: UNIQUE", "Twig Charm", "Twig Focus"]
    assert "Sockets: S" in lines and "Rune: Greater Iron Rune" in lines
    assert "Implicits: 2" in lines  # the 2 rune enchants, unique has none
    assert "{enchant}{rune}Bonded: +20 to maximum Life" in lines
    assert "{range:1}(20-40)% increased Spell Damage" in lines
    assert not any("fractured" in line for line in lines)  # mods of the old item do not move


def test_rare_item_text_keeps_specials():
    aff = [{"type": "Prefix", "lines": ["(30-40)% increased Spell Damage"]}]
    text = gu.rare_item_text(
        "Twig Focus", ["Quality: 20"], ["{enchant}{rune}x"], aff, kept=["{fractured}+1 to Y"]
    )
    lines = text.strip().splitlines()
    assert lines[:4] == ["Rarity: RARE", "Crafted Ceiling", "Twig Focus", "Item Level: 86"]
    assert lines[4:] == [
        "Quality: 20",
        "Implicits: 1",
        "{enchant}{rune}x",
        "{fractured}+1 to Y",
        "{range:1}(30-40)% increased Spell Damage",
    ]


def test_slot_xml_helpers_and_empty_slot():
    xml = build_xml({"Weapon 2": FOCUS_ITEM, "Ring 1": RING_ITEM})
    assert "Damnation Star" in gu.slot_item_text(xml, "Weapon 2")
    assert gu.slot_item_text(xml, "Weapon 2 Swap") == ""
    assert gu.slot_item_text(xml, "Helmet") == ""
    new = gu.with_item(xml, "Ring 1", "\nRarity: UNIQUE\nSimple Loop\nRing\n")
    assert "Simple Loop" in gu.slot_item_text(new, "Ring 1")
    assert "Damnation Star" in gu.slot_item_text(new, "Weapon 2")
    assert gu.with_item(xml, "Weapon 2 Swap", "x") == ""


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

BASE = {
    "CombinedDPS": 1000,
    "TotalEHP": 10000,
    "Str": 50,
    "ReqStr": 60,
    "Dex": 0,
    "ReqDex": 0,
    "Int": 0,
    "ReqInt": 0,
    "ManaPerSecondCost": 100,
    "ManaRegenRecovery": 50,
}


def test_sustain_deficit():
    o = {"ManaPerSecondCost": 100, "ManaRegenRecovery": 30, "ManaLeechGainRate": 20}
    o.update({"LifePerSecondCost": 10, "LifeRegenRecovery": 50})
    assert gu.sustain_deficit(o) == 50  # life surplus does not pay for mana


def test_reject_reasons():
    assert gu.reject_reason(dict(BASE), BASE) == ""
    assert gu.reject_reason({}, BASE) == "main skill not shown"
    assert gu.reject_reason({**BASE, "CombinedDPS": 0}, BASE) == "no DPS"
    assert gu.reject_reason({**BASE, "TotalEHP": 8999}, BASE) == "EHP below 90% of current"
    assert gu.reject_reason({**BASE, "TotalEHP": 9000}, BASE) == ""
    # already 10 Str short: 10 is allowed, 11 is not
    assert gu.reject_reason({**BASE, "Str": 49}, BASE) == "Str requirement unmet"
    assert gu.reject_reason({**BASE, "ReqDex": 1}, BASE) == "Dex requirement unmet"
    # deficit 50 -> allowance 50 * 1.1 + 25 = 80
    assert gu.reject_reason({**BASE, "ManaRegenRecovery": 21}, BASE) == ""
    assert gu.reject_reason({**BASE, "ManaRegenRecovery": 19}, BASE) == "cannot sustain skill costs"
    # mana regen must not go below zero (base regen >= 0)
    neg = {**BASE, "ManaPerSecondCost": 0, "ManaRegenRecovery": -5}
    assert gu.reject_reason(neg, BASE) == "cannot sustain skill costs"


def test_violation_orders_least_bad():
    assert gu.violation(dict(BASE), BASE) == 0
    small = gu.violation({**BASE, "TotalEHP": 8900}, BASE)
    big = gu.violation({**BASE, "TotalEHP": 5000}, BASE)
    assert 0 < small < big
    assert gu.violation({**BASE, "CombinedDPS": 0}, BASE) == 1e9


# ---------------------------------------------------------------------------
# Measurement + search (fake client)
# ---------------------------------------------------------------------------


def test_measurer_refinds_skill_after_group_renumbering():
    xml = build_xml({"Ring 1": RING_ITEM})
    client = FakeClient(skill_group=2, shift_on="Grants Skill")
    m = make_measurer(client)
    assert m.measure(xml)["CombinedDPS"] == 1000
    assert client.displayed[-1] == (2, 2)
    shifted = gu.with_item(xml, "Ring 1", RING_ITEM + "Grants Skill: Level 1 Thing\n")
    assert m.measure(shifted)["CombinedDPS"] == 1000
    assert client.displayed[-1] == (3, 2)  # found in the new group by name


def test_measurer_returns_empty_when_skill_gone():
    client = FakeClient()
    m = make_measurer(client)
    m.measure(build_xml({"Ring 1": RING_ITEM}))
    client.get_skill_parts = lambda group_index=None: {"skills": [{"name": "Other"}]}
    assert m.measure(build_xml({"Ring 1": RING_ITEM})) == {}


def test_unique_mode_ranks_valid_first_and_restores(data):
    xml = build_xml({"Weapon 2": FOCUS_ITEM, "Ring 1": RING_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Ring 1", "unique", 10, data=data, measurer=make_measurer(client)
    )
    names = [r["name"] for r in rep["candidates"]]
    assert set(names) == {"Ember Band", "Simple Loop", "Glass Loop"}
    assert rep["unique_files"] == ["ring"]
    glass = next(r for r in rep["candidates"] if r["name"] == "Glass Loop")
    assert not glass["valid"] and glass["reject"] == "EHP below 90% of current"
    assert names[-1] == "Glass Loop"  # highest DPS but invalid: ranked after valid ones
    assert rep["candidates"][0]["valid"]
    assert rep["restored"] is True and client.loaded == xml
    assert rep["tried"] == 3 and rep["valid"] == 2


def test_unique_mode_weapon_family_and_swap_slot(data):
    xml = build_xml({"Weapon 2": FOCUS_ITEM})
    xml = xml.replace('name="Weapon 2"', 'name="Weapon 2 Swap"', 1).replace(
        '<Slot name="Weapon 2 Swap" itemId="0"/>', ""
    )
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Weapon 2 Swap", "unique", 5, data=data, measurer=make_measurer(client)
    )
    assert rep["unique_files"] == ["focus", "shield"]
    assert {r["name"] for r in rep["candidates"]} == {"Twig Charm", "Old Board"}


def test_empty_slot_is_refused(data):
    xml = build_xml({"Weapon 1": FOCUS_ITEM})
    client = FakeClient(open_xml=xml)
    with pytest.raises(gu.GearSearchError, match="empty"):
        gu.find_gear_upgrade(client, "Weapon 2 Swap", "unique", data=data)


def test_bad_slot_and_mode(data):
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    with pytest.raises(gu.GearSearchError, match="Unknown slot"):
        gu.find_gear_upgrade(client, "Flask 1", "unique", data=data)
    with pytest.raises(gu.GearSearchError, match="Unknown mode"):
        gu.find_gear_upgrade(client, "Ring 1", "mirror", data=data)


def test_rare_ceiling_greedy_fill(data):
    xml = build_xml({"Weapon 2": FOCUS_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Weapon 2", "rare_ceiling", 3, data=data, measurer=make_measurer(client)
    )
    best = rep["candidates"][0]
    assert best["valid"]
    lines = [line for aff in best["affixes"] for line in aff]
    assert "(30-40)% increased Spell Damage" in lines
    assert "(10-15)% increased Cast Speed" in lines
    assert len(best["affixes"]) <= 6
    # runes and quality kept, old explicit mods gone
    assert "Rune: Greater Iron Rune" in best["text"]
    assert "{fractured}" not in best["text"]
    assert len(rep["single_affix_top"]) == 3
    assert len(rep["steps"]) == 6
    # 40% spell + 15% cast on a blank focus: 1000 * 1.4 * 1.15
    assert best["dps"] == 1610
    assert client.loaded == xml


def test_reroll_keeps_specials(data):
    xml = build_xml({"Weapon 2": FOCUS_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Weapon 2", "reroll_keep_specials", 5, data=data, measurer=make_measurer(client)
    )
    assert rep["kept"] == [
        "{fractured}+1 to Level of all Spell Skills",
        "{desecrated}+77 to maximum Energy Shield",
        "{crafted}26% increased Cast Speed",
    ]
    # plain lines: "84% increased Spell Damage" (prefix), "+21% to Fire Resistance" (suffix)
    assert (rep["prefixes"], rep["suffixes"]) == (1, 1)
    best = rep["candidates"][0]
    assert len(best["affixes"]) == 2
    for kept in rep["kept"]:
        assert kept in best["text"]
    # Cast Speed is already a kept (crafted) line: its group leaves the pool
    assert not any("Cast Speed" in line for aff in best["affixes"] for line in aff)


def test_reroll_refuses_unique(data):
    unique_focus = FOCUS_ITEM.replace("Rarity: RARE", "Rarity: UNIQUE")
    client = FakeClient(open_xml=build_xml({"Weapon 2": unique_focus}))
    with pytest.raises(gu.GearSearchError, match="needs a rare"):
        gu.find_gear_upgrade(
            client,
            "Weapon 2",
            "reroll_keep_specials",
            data=data,
            measurer=make_measurer(client),
        )
    assert client.loaded == client.open_xml  # restored even on failure


def test_consecutive_errors_abort(data):
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    m = make_measurer(client)
    calls = {"n": 0}
    real = m.measure

    def flaky(xml_text):
        calls["n"] += 1
        if calls["n"] > 2:  # base measurements succeed, every candidate fails
            raise ConnectionError("bridge gone")
        return real(xml_text)

    m.measure = flaky
    many = gu.PoBItemData(data.data_dir)
    many._uniques["ring"] = gu.parse_uniques(UNIQUES_RING) * 3
    with pytest.raises(gu.GearSearchError, match="in a row"):
        gu.find_gear_upgrade(client, "Ring 1", "unique", data=many, measurer=m)


def test_format_report_unique(data):
    xml = build_xml({"Ring 1": RING_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Ring 1", "unique", 10, data=data, measurer=make_measurer(client)
    )
    md = gu.format_gear_report(rep)
    assert "Gear upgrade search: Ring 1 (unique)" in md
    assert "Glass Loop" in md and "EHP below 90% of current" in md
    assert "```" in md  # best valid item text


def test_from_install_uses_resolved_tree(monkeypatch, data_dir):
    from src.pob import headless

    class RT:
        tree_dir = data_dir.parent

    monkeypatch.setattr(headless, "resolve_runtime", lambda pob_path=None: RT)
    d = gu.PoBItemData.from_install()
    assert d.data_dir == data_dir


# ---------------------------------------------------------------------------
# MCP handler (no PoB)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_handler_reports_unreachable(monkeypatch):
    from src import mcp_server

    server = mcp_server.PoE2BuildOptimizerMCP.__new__(mcp_server.PoE2BuildOptimizerMCP)

    class Dead:
        host, port = "127.0.0.1", 49299

        def is_connected(self):
            return False

    server.pob_client = None
    monkeypatch.setattr(server, "_get_pob_client", lambda port=49085: Dead(), raising=False)
    out = await server._handle_pob_find_gear_upgrade({"slot": "Helmet"})
    assert "not reachable" in out[0].text


# ---------------------------------------------------------------------------
# Live (own headless PoB on 49200+)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("POE2_MCP_RUN_HEADLESS") != "1" or not os.environ.get("POE2_MCP_GEAR_TEST_XML"),
    reason="launches a real headless PoB; set POE2_MCP_RUN_HEADLESS=1 and POE2_MCP_GEAR_TEST_XML",
)
def test_live_gear_upgrade_unique():
    from src.pob import headless
    from src.pob.client import PoBClient

    xml = Path(os.environ["POE2_MCP_GEAR_TEST_XML"]).read_text(encoding="utf-8")
    slot = os.environ.get("POE2_MCP_GEAR_TEST_SLOT", "Ring 1")
    port = headless.start_headless(int(os.environ.get("POE2_MCP_HEADLESS_TEST_PORT", "49201")))
    try:
        rep = gu.find_gear_upgrade(PoBClient(port=port, timeout=60), slot, "unique", xml_text=xml)
        assert rep["base"]["dps"] > 0
        assert rep["tried"] > 0
    finally:
        headless.stop_headless(port)
