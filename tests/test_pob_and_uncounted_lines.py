"""Item lines Path of Building leaves out of its DPS must be named before a swap.

Found on a real Firestorm build: the search offered +0.7% for a belt with "Storm Skills
have +1 to Limit" and did not say that the line, one more storm, is worth nothing in PoB.
"""

from pathlib import Path

import pytest

from src.optimizer import gear_upgrade as gu

OLD = "Rarity: UNIQUE\nByrnabas\nWide Belt\nStorm Skills have +1 to Limit\n+50 to maximum Life"
NEW = "Rarity: UNIQUE\nIngenuity\nUtility Belt\n+20 to maximum Life"


class FakePoB:
    def __init__(self, uncounted=None):
        self.uncounted, self.calls = uncounted, []

    def check_item(self, raw):
        self.calls.append(raw)
        if self.uncounted is None:
            raise RuntimeError("Unknown method: check_item")
        return {"uncounted": [ln for ln in self.uncounted if ln in raw]}


@pytest.mark.parametrize(
    "line",
    [
        "Storm Skills have +1 to Limit",
        "+1 to maximum number of Summoned Totems",
        "+2 to Ballista Totem Limit",
        "Temporary Minion Skills have +2 to Limit of Minions summoned",
        "You can have two Companions of different types",
        "+1 to maximum number of Spectres",
    ],
)
def test_lines_that_raise_a_limit_are_reported_even_with_an_older_addon(line):
    assert gu.uncounted_lines(FakePoB(), f"Belt\n{{range:1}}{{tags:x}}{line}") == [line]


@pytest.mark.parametrize(
    "line",
    [
        "+50 to maximum Life",
        "Inflicts a random Curse on you when your Totems die, ignoring Curse limit",
        "Limited to: 1",
        "Bonded: Storm Skills have +1 to Limit",
    ],
)
def test_other_lines_are_not(line):
    assert gu.uncounted_lines(FakePoB([]), f"Belt\n{line}") == []


def test_lines_pob_cannot_read_are_reported_without_crafting_and_gold():
    lines = [
        "Enemies have double Power",
        "Can roll Decay modifiers",
        "5% increased Quantity of Gold",
    ]
    assert gu.uncounted_lines(FakePoB(lines), "Belt\n" + "\n".join(lines)) == lines[:1]


def test_a_line_on_both_items_is_no_change_and_items_are_read_once():
    client = FakePoB(["Odd line"])
    changes = gu.uncounted_changes(
        client, [("A", OLD, NEW), ("B", OLD, NEW + "\nOdd line"), ("C", OLD, OLD)]
    )
    lost = ["Storm Skills have +1 to Limit"]
    assert changes == [("A", lost, []), ("B", lost, ["Odd line"])]
    assert len(client.calls) == 3


def report(uncounted):
    row = {"name": "Ingenuity", "base": "Utility Belt", "dps": 1007, "dps_change_pct": 0.7}
    row.update({"ehp": 500, "valid": True, "reject": "", "text": NEW})
    base = {"dps": 1000, "ehp": 500}
    return {"slot": "Belt", "mode": "unique", "skill": "Firestorm", "base": base} | {
        "candidates": [row],
        "uncounted": uncounted,
    }


def test_report_names_what_the_swap_loses_and_gains():
    text = gu.format_gear_report(
        report([("Ingenuity", ["A line"], []), ("Other", ["A line"], ["B line"])])
    )
    assert "Not in the DPS and EHP above" in text
    assert text.count("You would lose: A line") == 1 and "Other, you would gain: B line" in text
    text = gu.format_gear_report(report([("Belt", ["A"], []), ("Gloves", ["B"], [])]))
    assert "Belt, you would lose: A" in text and "Gloves, you would lose: B" in text
    assert "Not in the DPS" not in gu.format_gear_report(report([]))


def test_addon_lists_the_lines_pobs_parser_leaves_over():
    lupa = pytest.importorskip("lupa")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(
        r"""MCPConfig = { VERSION = "test" } function ConPrintf() end
        build = { calcsTab = {} }
        local Item = {}
        Item.__index = Item
        function Item:Item(raw)
            self.base = raw ~= "junk" and {} or nil
            self.runeModLines = { { line = "Rune line", extra = "Rune line" } }
            self.explicitModLines = {
                { line = "+5 to Life" },
                { line = "Split\nline", extra = "x" },
                { line = "Other variant", extra = "x", off = true },
            }
            return self
        end
        function Item:CheckModLineVariant(modLine) return not modLine.off end
        function new() return setmetatable({}, Item) end"""
    )
    addon = Path(__file__).resolve().parent.parent / "pob_addon/src/Addons/MCPBridge/commands.lua"
    lua.execute(addon.read_text(encoding="utf-8"))
    found = lua.eval('MCPCommands.check_item({ raw = "belt" }).uncounted')
    assert list(found.values()) == ["Rune line", "Split line"]
    assert lua.eval('MCPCommands.check_item({ raw = "junk" })')[0] is None
    assert lua.eval("MCPCommands.check_item({})")[0] is None
