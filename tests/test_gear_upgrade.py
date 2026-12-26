"""
Tests for src/optimizer/gear_upgrade.py (best item for one gear slot).

Everything runs without PoB: small fake Data/ files (Uniques, ModItem,
ModJewel, ModRunes, ModCorrupted, Bases) in tmp_path and a fake PoBClient whose outputs come from the item text in the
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

BASES_JEWEL = """itemBases["Metadata/Items/Jewels/JewelInt"] = {
	name = "Sapphire",
	type = "Jewel",
	tags = { default = true, intjewel = true, jewel = true, },
	implicitModTypes = { },
	req = { },
}
"""

BASES_HELMET = """itemBases["Metadata/Items/Armours/Helmets/Hat1"] = {
	name = "Iron Hat",
	type = "Helmet",
	subType = "Armour",
	tags = { armour = true, default = true, helmet = true, str_armour = true, },
	armour = { Armour = 50, },
	req = { },
}
"""

BASES_MISC = """itemBases["Metadata/Items/Wands/Wand1"] = {
	name = "Twig Wand",
	type = "Wand",
	tags = { default = true, onehand = true, wand = true, },
	req = { },
}
itemBases["Metadata/Items/Shields/Buckler1"] = {
	name = "Leather Buckler",
	type = "Shield",
	subType = "Evasion",
	tags = { armour = true, buckler = true, default = true, shield = true, },
	armour = { Evasion = 20, },
	req = { },
}
itemBases["Metadata/Items/Staves/Warstaff1"] = {
	name = "Long Quarterstaff",
	type = "Staff",
	subType = "Warstaff",
	tags = { default = true, twohand = true, warstaff = true, },
	weapon = { PhysicalMin = 7, PhysicalMax = 12, },
	req = { },
}
"""

MOD_JEWEL = (
    "return {\n"
    + "\n".join(
        [
            _mod(
                "JSpell",
                "Prefix",
                "(10-15)% increased Spell Damage",
                1,
                "JSpell",
                ["intjewel", "jewel"],
                [1, 0],
            ),
            # one mod, two lines: big damage for 6% of the build's defences
            _mod(
                "JGlass",
                "Prefix",
                '(40-50)% increased Spell Damage", "(6-6)% reduced Defences',
                1,
                "JGlass",
                ["intjewel", "jewel"],
                [1, 0],
            ),
            _mod("JStrOnly", "Prefix", "+(80-90) to maximum Life", 1, "JLife", ["strjewel"], [1]),
            _mod(
                "JCast",
                "Suffix",
                "(4-6)% increased Cast Speed",
                1,
                "JCast",
                ["intjewel", "jewel"],
                [1, 0],
            ),
            _mod("JInt", "Suffix", "+(5-8) to Intelligence", 1, "JInt", ["jewel"], [1]),
        ]
    )
    + "\n}\n"
)


def _rune(name: str, keys: List[str], line: str, *flags: str, typ: str = "Rune") -> str:
    body = "".join(
        f'\t\t["{k}"] = {{\n\t\t\t\ttype = "{typ}",\n\t\t\t\t"{line}",\n'
        + "".join(f"\t\t\t\t{f},\n" for f in flags)
        + "\t\t},\n"
        for k in keys
    )
    return f'\t["{name}"] = {{\n{body}\t}},\n'


MOD_RUNES = (
    "return {\n"
    + _rune(
        "Spell Rune",
        ["helmet"],
        "10% increased Spell Damage",
        "canSocketInUniqueItems = true",
        "canSocketInCorruptedSanctified = true",
    )
    + _rune(
        "Big Spell Rune",
        ["armour"],
        "30% increased Spell Damage",
        "canSocketInCorruptedSanctified = true",
    )
    + _rune(
        "Solo Core",
        ["helmet"],
        "40% increased Spell Damage",
        "limit = 1",
        "canSocketInUniqueItems = true",
        typ="SoulCore",
    )
    + _rune("Glass Rune", ["helmet"], "60% increased Spell Damage", "canSocketInUniqueItems = true")
    + _rune(
        "Crafter's Rune",
        ["helmet"],
        "Can have 1 additional Crafted Modifier",
        "canSocketInUniqueItems = true",
    )
    + _rune("Wand Rune", ["wand"], "90% increased Spell Damage")
    + "}\n"
)

MOD_CORRUPTED = (
    "return {\n"
    + "\n".join(
        [
            _mod(
                "CSpell1",
                "Corrupted",
                "(15-20)% increased Spell Damage",
                1,
                "CSpell",
                ["ring", "default"],
                [1, 0],
            ),
            _mod(
                "CSpell2",
                "Corrupted",
                "(50-60)% increased Spell Damage",
                90,
                "CSpell",
                ["ring", "default"],
                [1, 0],
            ),
            _mod(
                "CLife",
                "Corrupted",
                "+(20-30) to maximum Life",
                1,
                "CLife",
                ["ring", "default"],
                [1, 0],
            ),
            _mod(
                "CNoRing",
                "Corrupted",
                "(5-9)% increased Cast Speed",
                1,
                "CCast",
                ["ring", "focus"],
                [0, 1],
            ),
            # a prefix in the same file is not a corruption
            _mod("CPrefix", "Prefix", "+(1-2) to Strength", 1, "CStr", ["ring"], [1]),
        ]
    )
    + "\n}\n"
)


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
    (d / "Bases" / "jewel.lua").write_text(BASES_JEWEL, encoding="utf-8")
    (d / "Bases" / "helmet.lua").write_text(BASES_HELMET, encoding="utf-8")
    (d / "Bases" / "misc.lua").write_text(BASES_MISC, encoding="utf-8")
    (d / "ModJewel.lua").write_text(MOD_JEWEL, encoding="utf-8")
    (d / "ModRunes.lua").write_text(MOD_RUNES, encoding="utf-8")
    (d / "ModCorrupted.lua").write_text(MOD_CORRUPTED, encoding="utf-8")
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


def build_xml(slots: Dict[str, str], jewels: Optional[List[str]] = None) -> str:
    """A minimal PoB build: one item set, the given slot -> item text; ``jewels`` are
    socketed in the passive tree (item ids 51, 52, ... on nodes 101, 102, ...)."""
    items = []
    slot_els = []
    for n, (slot, text) in enumerate(slots.items(), 1):
        items.append(f'<Item id="{n}">{text}</Item>')
        slot_els.append(f'<Slot name="{slot}" itemId="{n}"/>')
    slot_els.append('<Slot name="Weapon 2 Swap" itemId="0"/>')
    sockets = []
    for k, text in enumerate(jewels or [], 1):
        items.append(f'<Item id="{50 + k}">{text}</Item>')
        sockets.append(f'<Socket nodeId="{100 + k}" itemId="{50 + k}"/>')
    sockets.append('<Socket nodeId="199" itemId="0"/>')
    return (
        '<PathOfBuilding2><Build level="90"/>'
        '<Tree activeSpec="1"><Spec title="Main"><Sockets>'
        f'{"".join(sockets)}</Sockets></Spec></Tree>'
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


# Fake rune effects (PoB rebuilds rune mods from the "Rune:" names): spell damage, defences lost.
RUNE_EFFECTS = {
    "Spell Rune": (10, 0),
    "Big Spell Rune": (30, 0),
    "Solo Core": (40, 0),
    "Glass Rune": (60, 6),
    "Crafter's Rune": (500, 0),  # huge, but it changes the item's crafted-mod allowance
    "Wand Rune": (900, 0),
}


def fake_outputs(xml_text: str) -> Dict[str, float]:
    """Toy calc: spell damage and cast speed scale DPS, life/ES give EHP, Glass Loop halves
    EHP, each "N% reduced Defences" (item line or Glass Rune) cuts EHP by N%."""
    root = ET.fromstring(xml_text)
    spell = cast = life = es = 0.0
    glass = False
    strength = 0.0
    defence_mult = 1.0
    for item in root.iter("Item"):
        for line in (item.text or "").splitlines():
            line = re.sub(r"^(\{[^}]*\})+", "", line.strip())
            if line.startswith("Rune:"):
                dmg, lost = RUNE_EFFECTS.get(line[5:].strip(), (0, 0))
                spell += dmg
                defence_mult *= 1 - lost / 100
            elif "reduced Defences" in line:
                defence_mult *= 1 - _max_roll(line) / 100
            elif "Spell Damage" in line:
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
        "TotalEHP": ehp * (0.5 if glass else 1.0) * defence_mult,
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
    shapes = data.affix_shapes()
    assert (frozenset({"#% increased Cast Speed"}), "Suffix") in shapes
    assert (frozenset({"#% increased Spell Damage"}), "Prefix") in shapes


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
    xml = build_xml({"Weapon 2": FOCUS_ITEM.replace("Corrupted\n", "")})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Weapon 2", "reroll_keep_specials", 5, data=data, measurer=make_measurer(client)
    )
    assert rep["kept"] == [
        "{fractured}+1 to Level of all Spell Skills",
        "{desecrated}+77 to maximum Energy Shield",
        "{crafted}26% increased Cast Speed",
    ]
    # 3 + 3 less the kept mods, never more than 3 new ones on top of the 3 kept
    assert (rep["prefixes"], rep["suffixes"]) == (2, 2)
    best = rep["candidates"][0]
    assert 1 <= len(best["affixes"]) <= 3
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
# jewel_ceiling / runes / corruption
# ---------------------------------------------------------------------------

OLD_JEWEL = """
Rarity: RARE
Old Gem
Sapphire
Item Level: 70
Implicits: 0
5% increased Cast Speed
"""
UNIQUE_JEWEL = """
Rarity: UNIQUE
Prism of Thought
Sapphire
Implicits: 0
+10 to Intelligence
"""
HELMET_ITEM = """
Rarity: RARE
Storm Crown
Iron Hat
Item Level: 82
Quality: 20
Sockets: S S S
Rune: Spell Rune
Rune: Crafter's Rune
Rune: Spell Rune
Implicits: 0
+10 to maximum Life
"""


def test_parse_bases_subtype_and_stat_blocks(data):
    hat = data.bases["Iron Hat"]
    assert hat["subType"] == "Armour" and hat["armour"] and not hat["weapon"]
    assert data.bases["Sapphire"]["type"] == "Jewel"


def test_socket_augment_types_per_pob(data):
    assert gu.socket_augment_types(data.bases["Iron Hat"]) == ("armour", "helmet")
    assert gu.socket_augment_types(data.bases["Twig Wand"]) == ("caster", "wand")
    assert gu.socket_augment_types(data.bases["Leather Buckler"]) == ("armour", "buckler")
    assert gu.socket_augment_types(data.bases["Long Quarterstaff"]) == ("weapon", "quarterstaff")
    assert gu.socket_augment_types(data.bases["Gold Ring"]) == (None, "ring")


def test_parse_runes(data):
    runes = data.runes()
    assert set(runes) == {
        "Spell Rune",
        "Big Spell Rune",
        "Solo Core",
        "Glass Rune",
        "Crafter's Rune",
        "Wand Rune",
    }
    assert runes["Spell Rune"]["keys"] == {"helmet"}
    assert runes["Spell Rune"]["unique_ok"] and runes["Spell Rune"]["corrupted_ok"]
    assert not runes["Big Spell Rune"]["unique_ok"]
    assert runes["Solo Core"]["limit"] == 1 and runes["Spell Rune"]["limit"] is None
    assert runes["Crafter's Rune"]["structural"]
    assert not runes["Glass Rune"]["structural"]


def test_jewel_and_corruption_pools(data):
    jewel = data.affix_pool("Sapphire", mod_file="ModJewel.lua")
    assert set(jewel) == {"JSpell", "JGlass", "JCast", "JInt"}  # strjewel-only Life excluded
    assert jewel["JGlass"]["lines"] == [
        "(40-50)% increased Spell Damage",
        "(6-6)% reduced Defences",
    ]
    corr = data.affix_pool("Gold Ring", mod_file="ModCorrupted.lua", types=("Corrupted",))
    # level-90 tier is above ilvl 86; ring weight 0 blocks Cast; the Prefix row is not read
    assert set(corr) == {"CSpell", "CLife"}
    assert corr["CSpell"]["lines"] == ["(15-20)% increased Spell Damage"]
    with pytest.raises(gu.GearSearchError, match="not found"):
        data.mod_file("ModNothing.lua")


def test_item_text_helpers():
    assert gu.item_runes(HELMET_ITEM) == ["Spell Rune", "Crafter's Rune", "Spell Rune"]
    new = gu.set_runes(HELMET_ITEM, ["Glass Rune", "Crafter's Rune", "Solo Core"])
    assert gu.item_runes(new) == ["Glass Rune", "Crafter's Rune", "Solo Core"]
    assert "+10 to maximum Life" in new
    assert gu.is_corrupted(FOCUS_ITEM) and not gu.is_corrupted(RING_ITEM)
    assert gu.is_corrupted("Rarity: RARE\nX\nGold Ring\nMirrored")
    text = gu.corrupted_item_text(RING_ITEM, ["(15-20)% increased Spell Damage"])
    lines = text.strip().splitlines()
    assert lines[4:8] == [
        "Implicits: 2",
        "13% increased Rarity of Items found",
        "{range:1}(15-20)% increased Spell Damage",
        "+10 to maximum Life",
    ]
    assert lines[-1] == "Corrupted"
    with pytest.raises(gu.GearSearchError, match="Implicits"):
        gu.corrupted_item_text("Rarity: RARE\nX\nGold Ring", ["a"])


def test_tree_jewels_and_with_item_id():
    xml = build_xml({"Ring 1": RING_ITEM}, jewels=[OLD_JEWEL, UNIQUE_JEWEL])
    found = gu.tree_jewels(xml)
    assert [(i, n) for i, n, _ in found] == [("51", "101"), ("52", "102")]
    new = gu.with_item_id(xml, "51", "\nRarity: RARE\nNew\nSapphire\n")
    assert "New" in gu.tree_jewels(new)[0][2]
    assert "Miracle Knuckle" in gu.slot_item_text(new, "Ring 1")


def test_jewel_ceiling_floor_does_not_drift(data):
    """Jewel 1 takes the glass prefix (EHP 94% of start: valid). The same prefix on
    jewel 2 would leave 88% of the start, which only passes against the drifted
    state (94% * 0.9 = 84.6%); the floor stays at the start, so jewel 2 does not take it."""
    xml = build_xml({"Ring 1": RING_ITEM}, jewels=[OLD_JEWEL, OLD_JEWEL, UNIQUE_JEWEL])
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "", "jewel_ceiling", 10, data=data, measurer=make_measurer(client)
    )
    assert rep["slot"] == "Tree jewels" and rep["current_item"] is None
    first, second = rep["candidates"]
    assert first["item_id"] == "51" and second["item_id"] == "52"  # step order kept
    assert first["upgraded"] and "reduced Defences" in first["text"]
    assert second["upgraded"] and "reduced Defences" not in second["text"]
    # only the glass prefix was left for the 4th affix: greedy leaves that slot open
    assert len(second["affixes"]) == 3
    assert rep["skipped"] == [{"item_id": "53", "name": "Prism of Thought", "reason": "not a rare"}]
    base_ehp = rep["base"]["ehp"]
    assert rep["final"]["valid"] and rep["final"]["ehp"] >= base_ehp * 0.9
    assert rep["final"]["dps"] > rep["base"]["dps"]
    assert client.loaded == xml  # original build restored
    md = gu.format_gear_report(rep)
    assert "Tree jewels (jewel_ceiling)" in md and "Jewel 51 (tree node 101)" in md


def test_jewel_ceiling_keeps_better_jewel(data):
    best_jewel = OLD_JEWEL.replace("5% increased Cast Speed", "900% increased Spell Damage")
    xml = build_xml({"Ring 1": RING_ITEM}, jewels=[best_jewel])
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Helmet", "jewel_ceiling", data=data, measurer=make_measurer(client)
    )
    assert not rep["candidates"][0]["upgraded"]
    assert rep["final"]["dps"] == rep["base"]["dps"]
    assert "No re-rolled jewel beats" in gu.format_gear_report(rep)


def test_jewel_ceiling_without_jewels(data):
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    with pytest.raises(gu.GearSearchError, match="No jewels"):
        gu.find_gear_upgrade(client, "", "jewel_ceiling", data=data, measurer=make_measurer(client))
    assert client.loaded == client.open_xml


def test_runes_lock_structural_and_floor_does_not_drift(data):
    """Socket 1 takes Glass Rune (60 dmg, EHP 94% of start). Socket 3 would take a second
    Glass Rune (88% of start, valid only against the drifted state): it must take the
    best rune that keeps the start's floor instead (Solo Core, 40). Crafter's Rune is
    locked; Wand Rune does not fit a helmet; Big Spell Rune (armour) does."""
    xml = build_xml({"Helmet": HELMET_ITEM, "Ring 1": RING_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(client, "Helmet", "runes", data=data, measurer=make_measurer(client))
    socks = rep["sockets"]
    assert socks[0]["after"] == "Glass Rune"
    assert socks[1] == {
        "socket": 2,
        "before": "Crafter's Rune",
        "after": "Crafter's Rune",
        "locked": True,
    }
    assert socks[2]["after"] == "Solo Core"
    assert rep["rune_categories"] == ["armour", "helmet"]
    assert rep["rune_pool"] == 4  # Spell, Big Spell, Solo, Glass (no Crafter's, no Wand)
    row = rep["candidates"][0]
    assert row["valid"] and row["runes"] == ["Glass Rune", "Crafter's Rune", "Solo Core"]
    assert gu.item_runes(row["text"]) == row["runes"]
    assert client.loaded == xml
    md = gu.format_gear_report(rep)
    assert "locked" in md and "Rune: Solo Core" in md


def test_runes_respect_limit_unique_and_lock(data):
    """Solo Core (limit 1) already sits in the gloves; the helmet is unique, so Big Spell
    Rune (no unique sockets) is out. A structural rune is never swapped in."""
    unique_hat = HELMET_ITEM.replace("Rarity: RARE", "Rarity: UNIQUE")
    gloves = "\nRarity: RARE\nGrip\nIron Hat\nSockets: S\nRune: Solo Core\nImplicits: 0\n"
    xml = build_xml({"Helmet": unique_hat, "Gloves": gloves})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(client, "Helmet", "runes", data=data, measurer=make_measurer(client))
    runes = rep["candidates"][0]["runes"]
    assert runes[1] == "Crafter's Rune"
    assert "Solo Core" not in runes and "Big Spell Rune" not in runes
    assert runes[0] == "Glass Rune" and runes[2] == "Spell Rune"


def test_runes_need_sockets(data):
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    with pytest.raises(gu.GearSearchError, match="no rune sockets"):
        gu.find_gear_upgrade(client, "Ring 1", "runes", data=data, measurer=make_measurer(client))


def test_corruption_mode(data):
    xml = build_xml({"Ring 1": RING_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "Ring 1", "corruption", 5, data=data, measurer=make_measurer(client)
    )
    assert rep["pool"] == 2 and rep["tried"] == 2
    best = rep["candidates"][0]
    assert best["implicit"] == ["(15-20)% increased Spell Damage"]
    assert best["dps"] == 1200 and best["valid"]
    assert "Implicits: 2" in best["text"] and best["text"].endswith("Corrupted")
    assert client.loaded == xml
    md = gu.format_gear_report(rep)
    assert "Corruption implicit" in md and "(15-20)% increased Spell Damage" in md


def test_corruption_refuses_corrupted_item(data):
    client = FakeClient(open_xml=build_xml({"Weapon 2": FOCUS_ITEM}))
    with pytest.raises(gu.GearSearchError, match="already corrupted"):
        gu.find_gear_upgrade(
            client, "Weapon 2", "corruption", data=data, measurer=make_measurer(client)
        )
    assert client.loaded == client.open_xml


def test_corruption_floor_uses_start_build(data, monkeypatch):
    """A corruption that costs EHP below 90% of the start is rejected."""
    corr = MOD_CORRUPTED.replace(
        '"+(20-30) to maximum Life"',
        '"(80-90)% increased Spell Damage", "(20-20)% reduced Defences"',
    )
    (data.data_dir / "ModCorrupted.lua").write_text(corr, encoding="utf-8")
    fresh = gu.PoBItemData(data.data_dir)
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    rep = gu.find_gear_upgrade(
        client, "Ring 1", "corruption", data=fresh, measurer=make_measurer(client)
    )
    glass = next(r for r in rep["candidates"] if "reduced Defences" in r["name"])
    assert not glass["valid"] and glass["reject"] == "EHP below 90% of current"
    assert rep["candidates"][0]["valid"]


# ---------------------------------------------------------------------------
# slot "all" (runes / corruption sweep + combination)
# ---------------------------------------------------------------------------


def test_corruption_all_slots_skips_and_combines(data):
    """Two rings improve (+20% spell each), the corrupted focus and the helmet with no
    corruption pool are skipped with their reasons, and both rings combine."""
    xml = build_xml(
        {"Weapon 2": FOCUS_ITEM, "Helmet": HELMET_ITEM, "Ring 1": RING_ITEM, "Ring 2": RING_ITEM}
    )
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "all", "corruption", data=data, measurer=make_measurer(client)
    )
    by_slot = {s["slot"]: s for s in rep["slots"]}
    assert len(rep["slots"]) == len(gu.GEAR_SLOTS)
    assert by_slot["Weapon 2"]["skip"] == "already corrupted (or mirrored)"
    assert "no corruption implicits" in by_slot["Helmet"]["skip"]
    assert by_slot["Belt"]["skip"] == "empty"
    for ring in ("Ring 1", "Ring 2"):
        r = by_slot[ring]
        assert r["improves"] and r["valid"] and r["change"] == "(15-20)% increased Spell Damage"
        assert r["text"].endswith("Corrupted")
    base = rep["base"]["dps"]
    # spell damage 84 (focus) + 520 (helmet runes) = 604%; each ring corruption adds 20
    assert by_slot["Ring 1"]["dps"] == round(base * 7.24 / 7.04)
    combined = rep["combined"]
    assert combined["slots"] == ["Ring 1", "Ring 2"]
    assert combined["dps"] == round(base * 7.44 / 7.04)
    assert combined["reload_dps"] == combined["dps"]
    assert rep["subsets_measured"] == 3 and rep["dropped_slots"] == []
    assert rep["tried"] == 4 and rep["current_item"] is None
    assert client.loaded == xml  # original build restored
    md = gu.format_gear_report(rep)
    assert "Gear upgrade search: all (corruption)" in md
    assert "Skipped Weapon 2 (Damnation Star): already corrupted" in md
    assert "- Empty:" in md and "Best combination**: Ring 1, Ring 2" in md
    assert md.count("Items > Create custom") == 2


def test_runes_all_slots_respects_limit_across_items(data):
    """Without Glass Rune: the helmet takes Solo Core (limit 1) + Big Spell Rune, the
    gloves take Solo Core. Each is legal on its own; together Solo Core would sit in two
    items, so that subset is skipped and the helmet alone is the best combination."""
    glass = _rune(
        "Glass Rune", ["helmet"], "60% increased Spell Damage", "canSocketInUniqueItems = true"
    )
    assert glass in MOD_RUNES
    (data.data_dir / "ModRunes.lua").write_text(MOD_RUNES.replace(glass, ""), encoding="utf-8")
    fresh = gu.PoBItemData(data.data_dir)
    gloves = "\nRarity: RARE\nGrip\nIron Hat\nSockets: S\nRune: Spell Rune\nImplicits: 0\n"
    xml = build_xml({"Helmet": HELMET_ITEM, "Gloves": gloves, "Ring 1": RING_ITEM})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(client, "all", "runes", data=fresh, measurer=make_measurer(client))
    by_slot = {s["slot"]: s for s in rep["slots"]}
    assert by_slot["Ring 1"]["skip"] == "no rune sockets"
    assert (
        "Solo Core" in by_slot["Helmet"]["change"]
        and "Big Spell Rune" in by_slot["Helmet"]["change"]
    )
    assert by_slot["Gloves"]["change"] == "socket 1: Spell Rune -> Solo Core"
    assert rep["subsets_over_rune_limit"] == 1 and rep["subsets_measured"] == 2
    # base spell 530 (10 + 500 + 10 + 10): helmet +50 -> 580, gloves +30 -> 560
    assert rep["base"]["dps"] == 6300
    assert by_slot["Helmet"]["dps"] == 6800 and by_slot["Gloves"]["dps"] == 6600
    assert rep["combined"]["slots"] == ["Helmet"] and rep["combined"]["dps"] == 6800
    assert client.loaded == xml
    md = gu.format_gear_report(rep)
    assert "1 skipped for breaking a rune's 'Limited to'" in md


def test_all_slots_caps_combination_at_six(data):
    """Seven slots improve: the six rings (+20% spell on 184%) beat the focus (+9% cast on
    126%), so the focus is left out of the combination and the report says so."""
    focus = FOCUS_ITEM.replace("Corrupted\n", "")
    slots = {k: RING_ITEM for k in ("Ring 1", "Ring 2", "Ring 3", "Amulet", "Belt", "Helmet")}
    xml = build_xml({"Weapon 2": focus, **slots})
    client = FakeClient(open_xml=xml)
    rep = gu.find_gear_upgrade(
        client, "all", "corruption", data=data, measurer=make_measurer(client)
    )
    assert sum(s.get("improves", False) for s in rep["slots"]) == 7
    assert rep["dropped_slots"] == ["Weapon 2"]
    assert len(rep["combined_slots"]) == 6 and rep["subsets_measured"] == 63
    assert sorted(rep["combined"]["slots"]) == sorted(slots)
    assert "only the top 6 by single-slot gain" in gu.format_gear_report(rep)


def test_all_slots_only_for_sweep_modes(data):
    client = FakeClient(open_xml=build_xml({"Ring 1": RING_ITEM}))
    with pytest.raises(gu.GearSearchError, match="works only with modes runes, corruption"):
        gu.find_gear_upgrade(client, "all", "unique", data=data)


def test_all_slots_no_improvement(data):
    big = RING_ITEM.replace("+10 to maximum Life", "+10 to maximum Life\n900% increased Cast Speed")
    life_only = MOD_CORRUPTED.replace("Spell Damage", "Rarity of Gold")
    (data.data_dir / "ModCorrupted.lua").write_text(life_only, encoding="utf-8")
    client = FakeClient(open_xml=build_xml({"Ring 1": big}))
    rep = gu.find_gear_upgrade(
        client,
        "all",
        "corruption",
        data=gu.PoBItemData(data.data_dir),
        measurer=make_measurer(client),
    )
    assert rep["combined"] is None and rep["combined_slots"] == []
    assert "nothing to combine" in gu.format_gear_report(rep)


def test_all_slots_circuit_breaker_still_aborts(data):
    xml = build_xml({"Ring 1": RING_ITEM, "Ring 2": RING_ITEM, "Ring 3": RING_ITEM})
    client = FakeClient(open_xml=xml)
    m = make_measurer(client)
    calls = {"n": 0}
    real = m.measure

    def flaky(xml_text):
        calls["n"] += 1
        if calls["n"] > 2:  # base measurements succeed, every candidate fails
            raise ConnectionError("bridge gone")
        return real(xml_text)

    m.measure = flaky
    with pytest.raises(gu.MeasureFailure, match="in a row"):
        gu.find_gear_upgrade(client, "all", "corruption", data=data, measurer=m)
    assert client.loaded == xml  # restore still runs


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


def test_tool_schema_lists_new_modes():
    from src import mcp_server

    assert {"jewel_ceiling", "runes", "corruption"} <= set(mcp_server.GEAR_UPGRADE_MODES)


def test_tool_schema_accepts_all_slots():
    from src import mcp_server

    src = Path(mcp_server.__file__).read_text(encoding="utf-8")
    assert 'list(GEAR_UPGRADE_SLOTS) + ["all"]' in src
    assert gu.ALL_SLOTS == "all" and set(gu.SWEEP_MODES) == {"runes", "corruption"}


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


@pytest.mark.skipif(
    os.environ.get("POE2_MCP_RUN_HEADLESS") != "1" or not os.environ.get("POE2_MCP_GEAR_TEST_XML"),
    reason="launches a real headless PoB; set POE2_MCP_RUN_HEADLESS=1 and POE2_MCP_GEAR_TEST_XML",
)
def test_live_gear_upgrade_corruption():
    """Corruption mode on an uncorrupted slot (POE2_MCP_GEAR_TEST_SLOT, default Ring 1)."""
    from src.pob import headless
    from src.pob.client import PoBClient

    xml = Path(os.environ["POE2_MCP_GEAR_TEST_XML"]).read_text(encoding="utf-8")
    slot = os.environ.get("POE2_MCP_GEAR_TEST_SLOT", "Ring 1")
    port = headless.start_headless(int(os.environ.get("POE2_MCP_HEADLESS_TEST_PORT", "49201")))
    try:
        rep = gu.find_gear_upgrade(
            PoBClient(port=port, timeout=60), slot, "corruption", xml_text=xml
        )
        assert rep["tried"] == rep["pool"] > 0
        best = rep["candidates"][0]
        assert best["text"].endswith("Corrupted")
        if best["valid"]:
            assert best["dps"] > 0
    finally:
        headless.stop_headless(port)
