"""A swapped-in item must be measured with its own rolls, not the old item's.

Found on real builds: PoB saves each line's roll as <ModRange id="N" range="0.5"/> beside
the item text and applies it after reading the text. The gear search replaced the text only,
so every "maximum roll" candidate was measured with average rolls.
"""

import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from src.optimizer import gear_upgrade as gu

TAGS = '<ModRange id="1" range="0.5"/><ModRange id="2" range="0.5"/>'
BUILD = f"""<PathOfBuilding2><Items activeItemSet="1">
<Item id="1">Rarity: RARE\nOld Ring\nIron Ring\n+10 to Dexterity{TAGS}</Item>
<Item id="2">Rarity: RARE\nOld Belt\nWide Belt\n+10 to Strength{TAGS}</Item>
<ItemSet id="1"><Slot name="Ring 1" itemId="1"/><Slot name="Belt" itemId="2"/></ItemSet>
</Items></PathOfBuilding2>"""
NEW = "Rarity: RARE\nNew Ring\nIron Ring\n{range:1}+(10-20) to Dexterity"


def items(xml):
    return {i.get("id"): i for i in ET.fromstring(xml).iter("Item")}


@pytest.mark.parametrize(
    "swap",
    [lambda: gu.with_item(BUILD, "Ring 1", NEW), lambda: gu.with_item_id(BUILD, "1", NEW)],
    ids=["gear slot", "tree jewel"],
)
def test_swapping_an_item_drops_the_old_items_rolls_only(swap):
    found = items(swap())
    assert found["1"].text == NEW
    assert found["1"].findall("ModRange") == []
    assert len(found["2"].findall("ModRange")) == 2


def test_text_of_the_worn_item_is_unchanged_by_reading_it():
    assert "Old Ring" in gu.slot_item_text(BUILD, "Ring 1")
    assert len(items(BUILD)["1"].findall("ModRange")) == 2


JEWEL_BUILD = f"""<PathOfBuilding2><Items activeItemSet="1">
<Item id="7">Rarity: RARE\nOdd Eye\nSapphire\nImplicits: 0\nOdd line{TAGS}</Item>
<ItemSet id="1"/></Items>
<Tree activeSpec="1"><Spec><Sockets><Socket nodeId="99" itemId="7"/></Sockets></Spec></Tree>
</PathOfBuilding2>"""


@pytest.mark.parametrize("upgraded, lines", [(True, ["Odd line"]), (False, None)])
def test_jewel_search_names_lines_pob_leaves_out(monkeypatch, upgraded, lines):
    class Client:
        def check_item(self, raw):
            return {"uncounted": ["Odd line"] if "Odd line" in raw else []}

    class Measurer:
        skill, loads = "Spark", 0

        def measure(self, xml):
            return {"CombinedDPS": 100.0, "TotalEHP": 100.0}

    row = {"name": "Odd Eye (Sapphire)", "item_id": "7", "text": "New jewel", "upgraded": upgraded}
    row.update({"valid": True, "dps": 110, "ehp": 100})
    monkeypatch.setattr(gu, "minion_dps_note", lambda client: "")
    monkeypatch.setattr(gu, "search_jewels", lambda *args: {"rows": [row]})
    report = gu.find_gear_upgrade(
        Client(),
        "",
        "jewel_ceiling",
        xml_text=JEWEL_BUILD,
        data=SimpleNamespace(),
        restore=False,
        measurer=Measurer(),
    )
    assert report["uncounted"] == ([("Odd Eye (Sapphire)", lines, [])] if lines else [])
