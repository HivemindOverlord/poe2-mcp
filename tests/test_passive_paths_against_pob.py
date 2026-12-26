"""Passive tree paths checked against Path of Building's own pathing.

Reference distances come from PoB2 (commit 76a451c47) run headless: a new
character per class start, ``node.pathDist`` after BuildAllDependsAndPaths.
1000 means PoB cannot reach the node. No player build is stored here.
"""

from __future__ import annotations

import pytest

from src.parsers.passive_tree_resolver import get_resolver

# {class start node: {node: PoB distance}}
POB_DISTANCES = {
    44683: {
        45918: 20,
        52: 25,
        49363: 21,
        16498: 20,
        42680: 17,
        46882: 27,
        61834: 22,
        44373: 20,
        40399: 20,
        1546: 22,
        6178: 33,
        43423: 22,
        34473: 20,
        1155: 37,
        48006: 27,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
    47175: {
        45918: 20,
        52: 17,
        49363: 19,
        16498: 20,
        42680: 23,
        46882: 32,
        61834: 41,
        44373: 35,
        40399: 35,
        1546: 18,
        6178: 26,
        43423: 22,
        34473: 36,
        1155: 20,
        48006: 7,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
    50459: {
        45918: 28,
        52: 33,
        49363: 29,
        16498: 28,
        42680: 25,
        46882: 23,
        61834: 26,
        44373: 24,
        40399: 26,
        1546: 30,
        6178: 26,
        43423: 15,
        34473: 24,
        1155: 32,
        48006: 19,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
    50986: {
        45918: 28,
        52: 25,
        49363: 27,
        16498: 28,
        42680: 31,
        46882: 25,
        61834: 34,
        44373: 32,
        40399: 34,
        1546: 26,
        6178: 22,
        43423: 15,
        34473: 32,
        1155: 24,
        48006: 9,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
    54447: {
        45918: 13,
        52: 17,
        49363: 14,
        16498: 13,
        42680: 13,
        46882: 35,
        61834: 26,
        44373: 20,
        40399: 20,
        1546: 15,
        6178: 41,
        43423: 30,
        34473: 21,
        1155: 29,
        48006: 25,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
    61525: {
        45918: 13,
        52: 13,
        49363: 14,
        16498: 13,
        42680: 16,
        46882: 40,
        61834: 33,
        44373: 27,
        40399: 27,
        1546: 12,
        6178: 34,
        43423: 30,
        34473: 28,
        1155: 22,
        48006: 17,
        48549: 1000,
        53910: 1000,
        8415: 1000,
        5571: 1000,
        42275: 1000,
    },
}

WITCH = 54447
UNSEEN_PATH = 5571  # Oracle notable
FORBIDDEN_PATH = 53910  # needs The Unseen Path


@pytest.fixture(scope="module")
def resolver():
    return get_resolver()


@pytest.mark.parametrize("start", sorted(POB_DISTANCES))
def test_distances_match_pob(resolver, start):
    ours = {}
    for node_id in POB_DISTANCES[start]:
        path = resolver.find_path(start, node_id)
        ours[node_id] = path.distance if path else 1000
    assert ours == POB_DISTANCES[start]


@pytest.mark.parametrize("start", sorted(POB_DISTANCES))
def test_paths_are_linked_and_allocatable(resolver, start):
    for node_id, distance in POB_DISTANCES[start].items():
        if distance == 1000:
            continue
        path = resolver.find_path(start, node_id).path
        assert (path[0], path[-1], len(path)) == (start, node_id, distance + 1)
        for here, there in zip(path, path[1:]):
            assert there in resolver._adjacency[here]
        for node in resolver.resolve_many(path[1:]):
            assert not node.name.endswith(" Mastery"), node.name
            assert not node.ascendancy
            assert node.node_id not in resolver.CLASS_STARTS


def test_recommendations_stay_in_the_own_ascendancy(resolver):
    blood_mage_start = next(
        i
        for i, n in resolver._nodes.items()
        if n.get("is_ascendancy_start") and n.get("ascendancy") == "Blood Mage"
    )
    plain = resolver.find_nearest_notables([WITCH], limit=2000)
    assert {node.ascendancy for node, _ in plain} == {""}
    assert [d for _, d in plain] == sorted(d for _, d in plain)

    blood_mage = resolver.find_nearest_notables([WITCH, blood_mage_start], limit=2000)
    assert {node.ascendancy for node, _ in blood_mage} == {"", "Blood Mage"}


@pytest.mark.parametrize("ascendancy", ["Blood Mage", "Lich", "Abyssal Lich"])
def test_naming_the_ascendancy_opens_it(resolver, ascendancy):
    """PoB node lists hold the class start but not the ascendancy start."""
    found = resolver.find_nearest_notables([WITCH], limit=2000, ascendancy=ascendancy)
    homes = {node.ascendancy for node, _ in found}
    assert ascendancy in homes
    assert homes <= {"", ascendancy, ascendancy.replace("Abyssal ", "")}


def test_locked_nodes_open_once_their_requirement_is_allocated(resolver):
    druid = 61525
    assert resolver.find_path_from_build([druid], FORBIDDEN_PATH) is None
    missing = resolver.missing_requirements(FORBIDDEN_PATH, {druid})
    assert [n["name"] for n in missing] == ["The Unseen Path"]
    assert resolver.find_path_from_build([druid, UNSEEN_PATH], FORBIDDEN_PATH)


def test_unlinked_nodes_are_named_and_not_used_as_roots(resolver):
    far = 6178  # Power Shots, 41 points from the Witch start
    analysis = resolver.analyze_build([WITCH, far], find_recommendations=False)
    assert not analysis.is_connected
    assert "Power Shots" in analysis.connectivity_note
    neighbor = next(n for n in resolver._adjacency[far] if n not in resolver._image_only)
    assert resolver.find_path_from_build([WITCH, far], neighbor).start == WITCH


def test_a_second_class_start_is_accepted(resolver):
    """A jewel or passive can let a build start from another class's start."""
    ranger = 50459
    beside = next(
        n
        for n in sorted(resolver._adjacency[ranger])
        if not resolver._nodes[n].get("ascendancy") and not resolver._is_start(n)
    )
    analysis = resolver.analyze_build([WITCH, beside], find_recommendations=False)
    assert analysis.is_connected


@pytest.fixture(scope="module")
def ask(resolver):
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP()
    server.passive_tree_resolver = resolver

    async def call(target, *nodes):
        args = {"node_ids": list(nodes) or [WITCH], "target_notable": target}
        text = (await server._handle_analyze_passive_tree(args))[0].text
        return text.split("## Path to", 1)[1].split("## Nearest", 1)[0]

    return call


@pytest.mark.asyncio
async def test_tool_asks_for_missing_ascendancy_nodes(resolver):
    from src.mcp_server import PoE2BuildOptimizerMCP

    server = PoE2BuildOptimizerMCP()
    server.passive_tree_resolver = resolver
    blood_mage_node = next(
        i
        for i, n in resolver._nodes.items()
        if n.get("ascendancy") == "Blood Mage" and not n.get("is_ascendancy_start")
    )

    async def summary(*node_ids):
        args = {"node_ids": list(node_ids), "ascendancy": "Blood Mage"}
        return (await server._handle_analyze_passive_tree(args))[0].text

    assert "holds no Blood Mage nodes" in await summary(WITCH)
    assert "holds no Blood Mage nodes" not in await summary(WITCH, blood_mage_node)


@pytest.mark.asyncio
async def test_tool_finds_keystones(ask):
    text = await ask("mind over matter")
    assert "**Distance:** 13 nodes" in text
    assert "All Damage is taken from Mana before Life" in text


@pytest.mark.asyncio
async def test_tool_takes_the_nearer_of_two_nodes_with_one_name(ask):
    assert "**Distance:** 25 nodes" in await ask("Devastation")  # the other is 29 away


@pytest.mark.asyncio
async def test_tool_says_why_a_node_is_out_of_reach(ask):
    assert "belongs to the Titan ascendancy" in await ask("Earthbreaker")
    assert "needs The Unseen Path allocated first" in await ask("Forbidden Path")
    assert "Did you mean: Mind Over Matter" in await ask("Mind over Mater")
    assert "Already allocated" in await ask("Power Shots", WITCH, 6178)
    # stored as "Shuriken " in the game data
    assert "**Distance:**" in await ask("shuriken")
