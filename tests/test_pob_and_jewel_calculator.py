"""
The Undying Hate seed calculator (web page and its Python twin).

The page showed the right notable in 2.5% of cases, which is chance: it rolled once instead of
once per candidate. It also reached too far (1500 instead of 1260), counted masteries, and gave
attribute passives +5 Tribute instead of +3.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.calculator.jewel_radius import JewelRadiusSize, get_nodes_in_radius
from src.calculator.timeless_seed_mapper import ABYSS_LEADERS, TimelessSeedMapper

ROOT = Path(__file__).parent.parent
WEB = ROOT / "web"
TREE = json.loads((WEB / "static/data/passive_tree.json").read_text(encoding="utf-8"))
SOCKETS = sorted(int(key) for key, node in TREE.items() if node["name"] == "Jewel Socket")

# Known answers for a PoE1 jewel, Elegant Hubris: (node, seed / 20, place of the notable in the
# list), from PoB src/Data/TimelessJewelData/ElegantHubris.zip (MIT). Weights in list order.
WEIGHTS = [
    50,
    35,
    15,
    30,
    30,
    15,
    30,
    30,
    15,
    30,
    30,
    50,
    50,
    50,
    50,
    20,
    20,
    20,
    20,
    20,
    40,
    40,
    50,
    30,
    30,
    30,
    30,
    30,
    50,
    30,
    50,
    35,
    35,
    25,
    50,
    50,
    50,
    50,
    50,
    40,
    40,
    30,
    30,
    30,
    30,
]
KNOWN = [
    (32455, 3652, 13),
    (21634, 3525, 31),
    (36915, 672, 34),
    (544, 2071, 10),
    (1382, 843, 13),
    (15344, 4614, 11),
    (65108, 3577, 12),
    (47743, 584, 41),
    (17171, 6873, 36),
    (34666, 4732, 37),
    (50197, 1114, 10),
    (14606, 7861, 32),
    (45329, 1928, 23),
    (25738, 5266, 0),
    (13164, 5239, 9),
    (15852, 4875, 40),
]


@pytest.fixture(scope="module")
def mapper():
    mapper = TimelessSeedMapper(WEB / "static/data/abyss_spawn_weights.json")
    mapper._tree_data = TREE
    return mapper


def elegant_hubris():
    return [{"id": str(i), "name": str(i), "spawn_weight": w} for i, w in enumerate(WEIGHTS)]


def run_page_code(script):
    """The result of JavaScript that uses the page's own seedMapper.js."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    module = (WEB / "src/lib/seedMapper.js").as_uri()
    code = f"import * as page from '{module}'; console.log(JSON.stringify(await ({script})()));"
    done = subprocess.run(
        [node, "--input-type=module", "-e", code],
        capture_output=True,
        encoding="utf-8",
        cwd=WEB,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_known_jewels_give_the_known_notables(mapper, monkeypatch):
    monkeypatch.setattr(mapper, "notables", elegant_hubris())
    found = [int(mapper._select_notable_for_node(node, seed)[0]) for node, seed, _ in KNOWN]
    assert found == [place for _, _, place in KNOWN]


def test_page_gives_the_known_notables():
    found = run_page_code(
        f"""async () => {{
        const mapper = new page.TimelessSeedMapper({{ notables: {json.dumps(elegant_hubris())} }});
        return {json.dumps([known[:2] for known in KNOWN])}.map(
            ([node, seed]) => Number(mapper.selectNotableForNode(node, seed).id));
    }}"""
    )
    assert found == [place for _, _, place in KNOWN]


def test_page_and_python_agree(mapper):
    cases = [
        [socket, 79 + 4001 * i % 30899, list(ABYSS_LEADERS)[i % 5]]
        for i, socket in enumerate(SOCKETS)
    ]
    page = run_page_code(
        f"""async () => {{
        const read = async (name) => JSON.parse(
            await (await import('node:fs/promises')).readFile('static/data/' + name, 'utf8'));
        const mapper = new page.TimelessSeedMapper(
            await read('abyss_spawn_weights.json'), await read('passive_tree.json'));
        return {json.dumps(cases)}.map(([socket, seed, leader]) => {{
            const result = mapper.analyzeSeed(socket, seed, leader);
            return [result.totalTribute, result.transformedNodes
                .map((n) => [n.originalNodeId, n.newName, n.newId, n.tributeValue])
                .sort((a, b) => a[0] - b[0])];
        }});
    }}"""
    )
    for case, (tribute, nodes) in zip(cases, page):
        result = mapper.analyze_seed(*case)
        assert tribute == result.total_tribute
        assert nodes == sorted(
            [n.original_node_id, n.new_name, n.new_id, n.tribute_value]
            for n in result.transformed_nodes
        )


def test_radius_is_the_game_radius_on_the_tree():
    path = ROOT / "data/game/gameconstants/gameconstants.json"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        entry = text.split('"PassiveTreeJewelDistanceMultiplier"')[1].split("}")[0]
        assert '"scaled": 0.84' in entry
    assert JewelRadiusSize.VERY_LARGE.value == 1500 * 0.84
    assert run_page_code("async () => page.JEWEL_RADIUS.VERY_LARGE") == pytest.approx(1260)


def test_only_passives_that_grant_something_are_changed():
    for socket in SOCKETS:
        for node in get_nodes_in_radius(TREE, socket, JewelRadiusSize.VERY_LARGE.value):
            assert node.stats and not TREE[str(node.node_id)]["is_mastery"], node


def test_attribute_passives_stay_and_gain_three_tribute(mapper):
    seen = set()
    for socket in SOCKETS:
        for node in mapper.analyze_seed(socket, 1000, "Kurgal").transformed_nodes:
            if node.original_type != "small":
                assert node.tribute_value == 0
            elif node.original_name in ("Attribute", "Strength", "Dexterity", "Intelligence"):
                assert (node.new_name, node.tribute_value) == (node.original_name, 3)
                seen.add(node.original_name)
            else:
                assert (node.new_name, node.tribute_value) == ("Tribute", 5)
    assert "Attribute" in seen


def test_the_disabled_notable_never_appears(mapper):
    """Buried Animosity has weight 0."""
    found = {mapper._select_notable_for_node(55, seed)[1] for seed in range(79, 1600)}
    assert "Buried Animosity" not in found and len(found) == 29
