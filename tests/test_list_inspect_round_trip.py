"""Every name a list_all_* tool prints must open in its inspect tool.

An AI client copies names from a list straight into an inspect call. 261
ascendancy notables were listed as "Name (Ascendancy)", which
inspect_passive_node rejected.
"""

import asyncio
import re

import pytest

from src.mcp_server import EQUIPMENT_CLASSES, PoE2BuildOptimizerMCP

# (list tool, extra args, name pattern, inspect tool, its argument, check every Nth name)
ROUND_TRIPS = [
    ("list_all_supports", {}, r"^\*\*(.+?)\*\* \(Tier", "inspect_support_gem", "support_name", 1),
    # inspect_spell_gem takes ~60 ms a call, so sample.
    ("list_all_spells", {}, r"^\*\*(.+?)\*\*", "inspect_spell_gem", "spell_name", 5),
    ("list_all_keystones", {}, r"^## (.+)$", "inspect_keystone", "keystone_name", 1),
    ("list_all_notables", {}, r"^### (.+)$", "inspect_passive_node", "node_name", 1),
    ("list_all_uniques", {}, r"^- \*\*(.+?)\*\*", "inspect_unique", "unique_name", 1),
    ("list_all_base_items", {}, r"^- \*\*(.+?)\*\*", "inspect_base_item", "item_name", 1),
]
IDS = [r[0] for r in ROUND_TRIPS]


@pytest.fixture(scope="module")
def call():
    """Call tool handlers on one initialized server; close it afterwards."""
    loop = asyncio.new_event_loop()
    run = loop.run_until_complete
    server = PoE2BuildOptimizerMCP()
    run(server.initialize())
    yield lambda tool, args: run(getattr(server, f"_handle_{tool}")(args))[0].text
    run(server.cleanup())
    loop.close()


@pytest.mark.parametrize("tool,extra,pattern,inspect,arg,step", ROUND_TRIPS, ids=IDS)
def test_every_listed_name_can_be_inspected(call, tool, extra, pattern, inspect, arg, step):
    names = re.findall(pattern, call(tool, {**extra, "limit": 10_000}), re.M)
    assert len(names) > 30
    failed = []
    for name in dict.fromkeys(names[::step]):
        title = call(inspect, {arg: name}).lstrip().splitlines()[0].lower()
        bare = (
            re.sub(r" \([^()]+\)$", "", name).lower()
            if inspect == "inspect_passive_node"
            else name.lower()
        )
        if "not found" in title or bare not in title:
            failed.append((name, title))
    assert not failed, f"{len(failed)} listed names do not open: {failed[:5]}"


@pytest.mark.parametrize("tool,extra,pattern,inspect,arg,step", ROUND_TRIPS, ids=IDS)
def test_offset_pages_through_the_list(call, tool, extra, pattern, inspect, arg, step):
    first = re.findall(pattern, call(tool, {**extra, "limit": 6}), re.M)
    second = re.findall(pattern, call(tool, {**extra, "limit": 3, "offset": 3}), re.M)
    assert second == first[3:]


def test_ascendancy_suffix_picks_that_ascendancy(call):
    text = call("inspect_passive_node", {"node_name": "Altered Flesh (Infernalist)"})
    assert "Ascendancy notable (Infernalist, Witch)" in text


def test_nodes_sharing_a_name_are_both_reported(call):
    text = call("inspect_passive_node", {"node_name": "Strike True"})
    assert "19183" in text and "45177" in text


def test_unfiltered_base_items_are_equipment(call):
    text = call("list_all_base_items", {"limit": 10_000})
    assert "Quest Items" not in text and "Stackable Currency" not in text
    assert "Exalted Orb" in call("list_all_base_items", {"filter_name": "exalted"})
    assert "Body Armour" in EQUIPMENT_CLASSES and "Warstaff" in EQUIPMENT_CLASSES
