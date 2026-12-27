"""The guides name real tools and files, and their examples get a useful answer."""

import re
from pathlib import Path

import pytest
from mcp import types

from src.gem_renames import name_in_id, older_names
from src.mcp_server import PoE2BuildOptimizerMCP

ROOT = Path(__file__).resolve().parent.parent
GUIDES = [
    "README.md",
    "docs/README.md",
    "docs/AI_ASSISTANT_GUIDE.md",
    "docs/ARCHITECTURE.md",
    "docs/DEVELOPMENT.md",
    *(f"docs/guides/{p.name}" for p in sorted((ROOT / "docs" / "guides").glob("*.md"))),
]
_TOOL_LIKE = re.compile(
    r"`((?:inspect|list_all|pob|find|validate|search|analyze|import|export|get|check|explain"
    r"|calculate|rank|setup|compare|reconcile|report)_[a-z_]+)`"
)
NOT_TOOLS = {"pob_file_path", "pob_xml", "pob_code"}


@pytest.fixture
async def server():
    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    yield instance
    await instance.cleanup()


def _read(guide: str) -> str:
    return (ROOT / guide).read_text(encoding="utf-8")


def _anchors(text: str) -> set:
    headings = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}


@pytest.mark.parametrize("guide", GUIDES)
def test_links_scripts_and_counts(guide):
    text = _read(guide)
    for target in re.findall(r"\]\((?!https?:|mailto:)([^)\s]+)\)", text):
        path, _, anchor = target.partition("#")
        file = (ROOT / guide).parent / path if path else ROOT / guide
        assert file.exists(), target
        if anchor:
            assert anchor in _anchors(file.read_text(encoding="utf-8")), target
    for script in re.findall(r"python3? (scripts/[\w/]+\.py)", text):
        assert (ROOT / script).exists(), script
    assert not re.search(r"\b\d+ (?:MCP |registered |focused )?tools\b", text), "goes out of date"


@pytest.mark.asyncio
async def test_guides_name_only_tools_that_are_offered(server):
    handler = server.server.request_handlers[types.ListToolsRequest]
    listed = (await handler(types.ListToolsRequest(method="tools/list"))).root.tools
    offered = {tool.name for tool in listed}
    for guide in GUIDES:
        if guide != "docs/DEVELOPMENT.md":  # talks about code
            assert set(_TOOL_LIKE.findall(_read(guide))) - NOT_TOOLS <= offered, guide
    assert offered <= set(re.findall(r"`([a-z_]+)`", _read("README.md")))


def test_older_names_from_ids():
    assert name_in_id("SupportConcentratedEffectPlayer") == "Concentrated Effect"
    assert name_in_id("Metadata/Items/Gems/SupportGemFireInfusion") == "Fire Infusion"
    assert name_in_id("SupportRapidCastingTwoPlayer") == "Rapid Casting"
    found = older_names([("SupportOldNamePlayer", "New Name II"), ("SupportForkPlayer", "Fork")])
    assert found == {"old name": ["New Name II"]}


@pytest.mark.parametrize(
    "tool,arguments,expected",
    [
        (
            "inspect_support_gem",
            {"support_name": "Concentrated Effect"},
            "'Concentrated Effect' is now called Concentrated Area.",
        ),
        (
            "inspect_support_gem",
            {"support_name": "Added Fire Damage Support"},
            "is now called Fire Attunement.",
        ),
        (
            "validate_support_combination",
            {"support_gems": ["Inspiration", "Fork"]},
            "'Inspiration' is now called Efficiency I or Efficiency II.",
        ),
        (
            "inspect_spell_gem",
            {"spell_name": "Mirage Archer"},
            "'Mirage Archer' is now called Projected Mirage.",
        ),
    ],
)
@pytest.mark.asyncio
async def test_older_gem_names(server, tool, arguments, expected):
    reply = (await server.handle_call_tool(tool, arguments))[0].text
    assert expected in reply
    assert "Did you mean, for 'Inspiration'" not in reply


@pytest.mark.asyncio
async def test_todays_names_get_no_note(server):
    for name in ("Fork", "Concentrated Area", "Rapid Attacks I"):
        reply = await server.handle_call_tool("inspect_support_gem", {"support_name": name})
        assert "is now called" not in reply[0].text


@pytest.mark.asyncio
async def test_readme_examples(server):
    async def ask(tool, **arguments):
        return (await server.handle_call_tool(tool, arguments))[0].text

    both = ["Rapid Attacks I", "Rapid Attacks II"]
    assert "same gem family" in await ask("validate_support_combination", support_gems=both)
    for kind, first in (("PREFIX", "IncreasedLife"), ("SUFFIX", "Strength")):
        mods = await ask("get_available_mods", generation_type=kind, limit=200)
        assert f"### {first}\n" in mods
        assert "### Monster" not in mods and "### AssassinCoin" not in mods
