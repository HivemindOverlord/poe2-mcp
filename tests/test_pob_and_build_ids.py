"""
Tools take a build_id instead of the whole build.

import_pob returns about 40,000 characters, and every tool wanted all of it back. What the AI
left out was missing from the answer, and export_pob gave players a build without its gear.
"""

import json

import pytest
import pytest_asyncio

from src import mcp_server
from src.pob.known_builds import (
    BUILD_ID_TOOLS,
    MAX_BUILDS,
    OTHER_TOOLS,
    KnownBuilds,
    id_note,
)

XML = """<PathOfBuilding2>
<Build level="90" className="Witch" ascendClassName="Lich" mainSocketGroup="1" targetVersion="0_1">
<PlayerStat stat="Life" value="2000"/><PlayerStat stat="EnergyShield" value="3000"/>
<PlayerStat stat="FireResist" value="75"/><PlayerStat stat="ColdResist" value="75"/>
<PlayerStat stat="LightningResist" value="40"/>
</Build>
<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true" slot="Helmet">
<Gem nameSpec="Fireball" level="20" quality="0" enabled="true"/></Skill></SkillSet></Skills>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="1" ascendClassId="1" nodes="4,11578"/></Tree>
<Items activeItemSet="1">
<Item id="1">Rarity: RARE
Test Loop
Ruby Ring
Implicits: 0
+50 to maximum Life</Item>
<Item id="2">Rarity: RARE
Test Band
Sapphire Ring
Implicits: 0
+20 to maximum Life</Item>
<ItemSet id="1"><Slot name="Ring 1" itemId="1"/><Slot name="Ring 2" itemId="2"/></ItemSet></Items>
<Config/></PathOfBuilding2>"""


@pytest_asyncio.fixture
async def server():
    server = mcp_server.PoE2BuildOptimizerMCP()
    await server.initialize()
    yield server
    await server.cleanup()


async def call(server, name, **arguments):
    return (await server.handle_call_tool(name, arguments))[0].text


async def imported(server):
    text = await call(server, "import_pob", pob_xml=XML)
    return json.JSONDecoder().raw_decode(text[text.index("{\n") :])[0]


async def test_id_gives_the_same_answer_as_the_whole_build(server):
    build = await imported(server)
    for tool, argument in (
        ("validate_build_constraints", "character_data"),
        ("reconcile_defensive_stats", "pob_build"),
        ("export_pob", "character_data"),
    ):
        by_id = await call(server, tool, build_id=build["build_id"])
        assert by_id == await call(server, tool, **{argument: build})
        assert "not the whole import" not in by_id
        assert "rror" not in by_id[:40]
    tree = await call(server, "analyze_passive_tree", build_id=build["build_id"])
    assert "Error" not in tree[:40]


@pytest.mark.parametrize("part", ["items", "skills", "tree", "stats"])
async def test_a_part_left_out_is_named(server, part):
    build = await imported(server)
    del build[part]
    text = await call(server, "export_pob", character_data=build)
    if part == "stats":
        assert "`stats` is missing" in text
    else:
        assert text.startswith("> **This build is not the whole import:**")
        assert f"`{part}` is missing" in text and build["build_id"] in text


async def test_a_shortened_list_is_named(server):
    build = await imported(server)
    build["items"] = build["items"][:1]
    text = await call(server, "export_pob", character_data=build)
    assert "`items` has 1 of 2 entries" in text


async def test_typed_in_stats_get_no_warning(server):
    text = await call(server, "validate_build_constraints", character_data={"fire_res": 75})
    assert "not the whole import" not in text


async def test_changes_go_on_top_of_the_build(server):
    build = await imported(server)
    text = await call(
        server, "export_pob", build_id=build["build_id"], character_data={"level": 95}
    )
    new_id = text.split("**Build id:** `")[1].split("`")[0]
    changed = server.known_builds.parsed(new_id)
    assert changed["level"] == 95 and len(changed["items"]) == 2
    assert server.known_builds.parsed(build["build_id"])["level"] == 90


async def test_unknown_id_and_no_build_are_explained(server):
    text = await call(server, "export_pob", build_id="build-nope")
    assert "No build with the id" in text and "import_pob" in text
    for tool in ("export_pob", "validate_build_constraints", "analyze_passive_tree"):
        assert "`build_id`" in await call(server, tool)


async def test_every_tool_offers_the_option(server):
    for tool in BUILD_ID_TOOLS:
        assert "build_id" in await server._options_of(tool)


def test_text_tools_get_the_xml_unless_a_build_is_given():
    builds = KnownBuilds(lambda xml: {})
    build_id = builds.remember("<a/>")
    assert builds.fill("pob_load_build", {"build_id": build_id}) == {"xml": "<a/>"}
    assert builds.fill("import_pob", {"build_id": build_id}) == {"pob_xml": "<a/>"}
    assert builds.fill("pob_load_build", {"build_id": build_id, "code": "x"}) == {"code": "x"}
    assert all(tool in id_note(build_id) for tool in OTHER_TOOLS)


def test_same_build_same_id_and_old_ones_are_dropped():
    builds = KnownBuilds(lambda xml: {"xml": xml})
    first = builds.remember("<a/>")
    assert builds.remember("<a/>") == first
    builds.parsed(first)["xml"] = "changed by a tool"
    assert builds.parsed(first) == {"xml": "<a/>"}
    for number in range(MAX_BUILDS):
        builds.remember(f"<b{number}/>")
    with pytest.raises(ValueError, match="No build with the id"):
        builds.parsed(first)
