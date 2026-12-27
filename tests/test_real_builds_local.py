"""Real player builds through import, tree analysis and export (local only).

The builds belong to players and this repo is public, so they are never
committed: the test reads the git-ignored list in docs/ and skips without it
(always on GitHub). To use another list, or to run from a git worktree, set
POE2_MCP_BUILD_CODES to a text file with one PoB import code per line.

Failures name a build by its position in the list, never by its code or items.
"""

import asyncio
import base64
import json
import os
import re
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.parsers.passive_tree_resolver import get_resolver
from src.pob.reply_view import complete

DEFAULT_LIST = "PoE2LaunchConquerorsOfWraeclastListOfImportCodesForPoB.txt"
CODES_FILE = Path(
    os.environ.get("POE2_MCP_BUILD_CODES")
    or Path(__file__).resolve().parent.parent / "docs" / DEFAULT_LIST
)
STATES = {"Corrupted", "Twice Corrupted", "Mirrored", "Sanctified"}
SAVED_STATS = ("Life", "EnergyShield", "CombinedDPS", "TotalEHP", "FireResist")

pytestmark = pytest.mark.skipif(
    not CODES_FILE.is_file(), reason="no local list of real builds (see module docstring)"
)


def _decode(code):
    padded = code + "=" * (-len(code) % 4)
    return ET.fromstring(zlib.decompress(base64.urlsafe_b64decode(padded)).decode("utf-8"))


def _active(parent, tag, active_id, by_position=False):
    children = parent.findall(tag)
    if by_position:
        return children[int(active_id or 1) - 1]
    return next((c for c in children if c.get("id") == active_id), children[0])


def _nodes(root):
    tree = root.find("Tree")
    spec = _active(tree, "Spec", tree.get("activeSpec"), by_position=True)
    return {int(n) for n in (spec.get("nodes") or "").split(",") if n}


def _gem_count(root):
    skills = root.find("Skills")
    return len(list(_active(skills, "SkillSet", skills.get("activeSkillSet")).iter("Gem")))


@pytest.fixture(scope="module")
def builds():
    """[(position, source XML, import_pob JSON, tree analysis text, exported XML)]"""
    codes = [c.strip() for c in CODES_FILE.read_text(encoding="utf-8").splitlines() if c.strip()]

    async def run():
        server = PoE2BuildOptimizerMCP()
        await server.initialize()

        async def call(tool, **arguments):
            return (await server.handle_call_tool(tool, arguments))[0].text

        results = []
        try:
            for position, code in enumerate(codes, 1):
                source = _decode(code)
                text = await call("import_pob", pob_code=code)
                build = json.loads(text[text.index("\n{") + 1 :])
                analysis = await call("analyze_passive_tree", node_ids=sorted(_nodes(source)))
                exported = await call("export_pob", character_data=build)
                new_code = re.search(r"[\w\-+/=]{500,}", exported)
                new_xml = new_code and _decode(new_code[0].translate(str.maketrans("+/", "-_")))
                results.append((position, source, build, analysis, new_xml))
        finally:
            await server.cleanup()
        return results

    results = asyncio.run(run())
    assert results, f"{CODES_FILE.name} holds no codes"
    return results


def _assert_none(problems):
    assert not problems, f"{len(problems)} problems (build number, what): {problems[:8]}"


def test_identity_and_saved_stats(builds):
    problems = []
    for position, source, build, _, _ in builds:
        header = source.find("Build")
        for key, attribute in (("class", "className"), ("ascendancy", "ascendClassName")):
            if build[key] != header.get(attribute):
                problems.append((position, key))
        if build["level"] != int(header.get("level")):
            problems.append((position, "level"))
        saved = {s.get("stat"): s.get("value") for s in header.findall("PlayerStat")}
        read = build["stats"]["player"]
        for stat in SAVED_STATS:
            if stat in saved and read.get(stat) != pytest.approx(float(saved[stat])):
                problems.append((position, stat))
    _assert_none(problems)


def test_every_item_is_read_in_full(builds):
    problems = []
    for position, source, build, _, _ in builds:
        texts = [i.text or "" for i in source.find("Items").findall("Item")]
        if len(texts) != len(build["items"]):
            problems.append((position, "item count"))
            continue
        items = complete(build)["items"]  # from the reply alone
        for number, (text, item) in enumerate(zip(texts, items), 1):
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            where = f"item {number}"
            rarity = lines[0].split(":")[1].strip().title()
            if item["rarity"] != rarity or item["name"] != lines[1]:
                problems.append((position, f"{where} rarity or name"))
            if not item["base_type"]:
                problems.append((position, f"{where} base type missing"))
            elif rarity in ("Rare", "Unique") and item["base_type"] != lines[2]:
                problems.append((position, f"{where} base type"))
            start = next(i for i, line in enumerate(lines) if line.startswith("Implicits:"))
            body = lines[start + 1 :]
            mods = [re.sub(r"^(\{[^}]*\})+", "", line) for line in body if line not in STATES]
            if item["mods"] != mods:
                problems.append((position, f"{where} mods"))
            if bool(item.get("corrupted")) != bool({"Corrupted", "Twice Corrupted"} & set(body)):
                problems.append((position, f"{where} corrupted flag"))
    _assert_none(problems)


def test_nodes_and_gems(builds):
    problems = []
    for position, source, build, _, _ in builds:
        tree = build["tree"]
        if set(tree["allocated_nodes"]) | set(tree["ascendancy_nodes"]) != _nodes(source):
            problems.append((position, "passive nodes"))
        if sum(len(group["gems"]) for group in build["skills"]) != _gem_count(source):
            problems.append((position, "gem count"))
    _assert_none(problems)


def test_tree_analysis_names_the_class(builds):
    problems = []
    for position, source, _, analysis, _ in builds:
        found = re.search(r"Starting Class:\*\* (.*)", analysis)
        if not found or found[1] != source.find("Build").get("className"):
            problems.append((position, found[1] if found else "no class line"))
    _assert_none(problems)


def test_export_keeps_the_build(builds):
    problems = []
    for position, source, _, _, exported in builds:
        if exported is None:
            problems.append((position, "no code exported"))
            continue
        if _nodes(exported) != _nodes(source):
            problems.append((position, "passive nodes"))
        if len(exported.findall("Items/Item")) != len(source.findall("Items/Item")):
            problems.append((position, "item count"))
        if _gem_count(exported) != _gem_count(source):
            problems.append((position, "gem count"))
    _assert_none(problems)


def test_recommended_notables_can_be_allocated(builds):
    """Every suggested notable has a path of allocatable nodes of that length."""
    resolver = get_resolver()
    problems = []
    for position, source, _, analysis, _ in builds:
        allocated = _nodes(source)
        nearest = analysis.partition("## Nearest Unallocated Notables")[2]
        shown = re.findall(r"^### (.*) \((\d+) nodes away", nearest, re.M)
        if len(shown) != 5:
            problems.append((position, f"{len(shown)} notables"))
        for name, distance in shown:
            paths = [
                resolver.find_path_from_build(sorted(allocated), node.node_id)
                for node in resolver.find_by_name(name)
            ]
            if int(distance) not in [path.distance for path in paths if path]:
                problems.append((position, name))
    _assert_none(problems)
