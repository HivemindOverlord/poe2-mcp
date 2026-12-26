"""
MCP resources and prompts, asked for the way a client asks.

On 2026-12-26 every one of them failed: the resources compared a URL object
with a string, and the prompts were listed without a handler to fetch them.
"""

from __future__ import annotations

import asyncio
import re

import mcp.types as types
import pytest

from src.mcp_server import PoE2BuildOptimizerMCP

RESOURCES = ["items", "passives", "skills"]
MAX_CHARS = 60_000  # a client puts the whole text into the conversation


@pytest.fixture(scope="module")
def client():
    loop = asyncio.new_event_loop()
    server = PoE2BuildOptimizerMCP()
    loop.run_until_complete(server.initialize())

    def ask(request_type, method, **params):
        fields = {"method": method}
        if params:
            fields["params"] = params
        request = request_type.model_validate(fields)
        return loop.run_until_complete(server.server.request_handlers[request_type](request)).root

    yield ask
    loop.run_until_complete(server.cleanup())
    loop.close()


def _read(client, name) -> types.TextResourceContents:
    uri = f"poe2://game-data/{name}"
    return client(types.ReadResourceRequest, "resources/read", uri=uri).contents[0]


def _prompt(client, name, **arguments) -> str:
    result = client(types.GetPromptRequest, "prompts/get", name=name, arguments=arguments)
    return result.messages[0].content.text


def _tool(client, name, **arguments) -> str:
    request = {"name": name, "arguments": arguments}
    return client(types.CallToolRequest, "tools/call", **request).content[0].text


def test_every_listed_resource_can_be_read(client):
    listed = client(types.ListResourcesRequest, "resources/list").resources
    assert len(listed) == len(RESOURCES)
    for resource in listed:
        content = client(types.ReadResourceRequest, "resources/read", uri=str(resource.uri))
        text = content.contents[0].text
        assert content.contents[0].mimeType == resource.mimeType
        assert 5_000 < len(text) < MAX_CHARS, resource.uri
        assert "DNT" not in text


@pytest.mark.parametrize(
    "resource, expected",
    [
        ("items", "Amber Amulet"),
        ("passives", "**Chaos Inoculation**: Maximum Life is 1"),
        ("passives", "Judge, Jury, and Executioner;"),
        ("skills", "Fireball"),
        ("skills", "Fire Attunement"),
    ],
)
def test_resources_hold_real_game_data(client, resource, expected):
    assert expected in _read(client, resource).text


def test_listed_names_can_be_looked_up(client):
    lookups = {
        "items": ("inspect_base_item", "item_name"),
        "passives": ("inspect_passive_node", "node_name"),
        "skills": ("inspect_spell_gem", "spell_name"),
    }
    assert "not found" in _tool(client, "inspect_base_item", item_name="Zzqxj").lower()
    for resource, (tool, argument) in lookups.items():
        groups = re.findall(r"^## (.*?) \(\d+\)\n\n(.*)$", _read(client, resource).text, re.M)
        for group, names in groups:
            name = names.split("; ")[0]
            if group == "Support gems":
                text = _tool(client, "inspect_support_gem", support_name=name)
            else:
                text = _tool(client, tool, **{argument: name})
            assert name.lower() in text.lower() and "not found" not in text[:200].lower()


def test_unknown_names_are_explained(client):
    with pytest.raises(ValueError, match="Known: poe2://"):
        _read(client, "nope")
    with pytest.raises(ValueError, match="Known: analyze_build"):
        _prompt(client, "nope")


def test_every_listed_prompt_can_be_fetched(client):
    for prompt in client(types.ListPromptsRequest, "prompts/list").prompts:
        text = _prompt(client, prompt.name, **{a.name: "MARKER" for a in prompt.arguments})
        assert "MARKER" in text
        for argument in prompt.arguments:
            if argument.required:
                with pytest.raises(ValueError, match=f"needs `{argument.name}`"):
                    _prompt(client, prompt.name, **{argument.name: " "})


def test_prompts_name_only_tools_and_arguments_that_exist(client):
    tools = {t.name: t for t in client(types.ListToolsRequest, "tools/list").tools}
    known = set(tools) | set(tools["import_pob"].inputSchema["properties"])
    for build in ("eNabc", "C:/b.xml", "<PathOfBuilding2/>", "https://example.com/x", ""):
        text = _prompt(client, "optimize_for_goal", goal="damage", build=build)
        if build:
            text += _prompt(client, "analyze_build", build=build)
        named = set(re.findall(r"`(\w+)`", text))
        assert named and named <= known, named - known


@pytest.mark.parametrize(
    "build, field",
    [
        ("eNrtabc_-", "pob_code"),
        ('"C:\\Builds\\my build.xml"', "pob_file_path"),
        ("code.txt", "pob_file_path"),
        ("<PathOfBuilding2>", "pob_xml"),
    ],
)
def test_build_goes_to_the_right_import_field(client, build, field):
    assert f"as `{field}`:\n\n{build}" in _prompt(client, "analyze_build", build=build)


def test_links_are_not_passed_off_as_builds(client):
    text = _prompt(client, "analyze_build", build="https://example.com/abc")
    assert "can't open build links" in text


def test_a_given_build_is_not_mixed_up_with_the_open_one(client):
    given = _prompt(client, "optimize_for_goal", goal="damage", build="eNabc")
    assert "ask me before loading" in given
    opened = _prompt(client, "optimize_for_goal", goal="damage")
    assert "pob_get_build" in opened and "ask me before loading" not in opened
