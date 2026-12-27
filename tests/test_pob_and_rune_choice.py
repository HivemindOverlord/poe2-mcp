"""The rune search finds the best legal pair and names stronger runes a rule keeps out.

On six real two-socket items the socket-by-socket search matched every pair tried by brute
force, but a rune worth +14.7% that cost too much EHP was dropped without a word.
"""

from types import SimpleNamespace

from src.optimizer import gear_upgrade as gu

RUNES = {  # name: (DPS factor, EHP change)
    "None": (1.0, 0),
    "Weak": (1.1, 0),
    "Good": (1.2, 0),
    "Best": (1.3, 0),
    "Frail": (1.5, -200),
}
BASE = {"CombinedDPS": 121.0, "TotalEHP": 1000.0}
ITEM = "Rarity: RARE\nTest Bow\nBow\nSockets: S S\nRune: Weak\nRune: Weak\nImplicits: 0"
XML = f"""<PathOfBuilding2><Items activeItemSet="1"><Item id="1">{ITEM}</Item>
<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items></PathOfBuilding2>"""


class Runner:
    slot, src = "Weapon 1", XML

    def item(self, text):
        dps, ehp = 100.0, 1000.0
        for name in gu.item_runes(text):
            dps, ehp = dps * RUNES[name][0], ehp + RUNES[name][1]
        return {"CombinedDPS": dps, "TotalEHP": ehp}, ""


def search(names, limit=None):
    rune = {"keys": {"weapon"}, "unique_ok": True, "corrupted_ok": True, "structural": False}
    rune["level"] = 0
    table = {n: {**rune, "limit": limit} for n in names}
    bases = {"Bow": {"type": "Bow", "tags": {"weapon"}}}
    data = SimpleNamespace(bases=bases, runes=lambda: table, character_level=100)
    return gu.search_runes(Runner(), data, gu.split_item(ITEM), ITEM, BASE)


def test_best_legal_pair_is_found(monkeypatch):
    monkeypatch.setattr(gu, "socket_augment_types", lambda info: ("weapon", ""))
    found = search(["Weak", "Good", "Best"], limit=1)
    assert sorted(found["rows"][0]["runes"]) == ["Best", "Good"]
    assert found["held_back"] == []


def test_stronger_rune_that_breaks_a_rule_is_named(monkeypatch):
    monkeypatch.setattr(gu, "socket_augment_types", lambda info: ("weapon", ""))
    found = search(["Weak", "Good", "Frail"])
    assert found["rows"][0]["runes"] == ["Good", "Good"]
    held = found["held_back"][0]
    assert held["lines"] == ["Socket 2: Frail instead of Weak"] and held["dps"] == 180
    text = "\n".join(gu._format_runes({**found, "candidates": found["rows"]}))
    assert "Held back by a rule" in text
    assert "EHP would be 800, below 90% of your build's 1,000" in text
