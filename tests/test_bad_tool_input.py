"""Bad arguments, sent the way a client sends them (through the MCP SDK handler).

Nonsense must come back as a clear answer: no Python error text, no silently
wrong result, no answer too big for a client to read.
"""

import asyncio
import re

import mcp.types as types
import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.utils.tool_arguments import MAX_LIMIT, MINIMUMS

# Only these are swept. It is an allowlist because some tools act on the
# player's machine: setup_trade_auth opens a login browser, for one.
SWEPT = set(
    """search_items inspect_support_gem inspect_spell_gem list_all_supports list_all_spells
    import_pob export_pob get_formula explain_mechanic find_stat_sources find_best_supports
    calculate_character_dps validate_support_combination validate_build_constraints
    reconcile_defensive_stats analyze_passive_tree list_all_keystones inspect_keystone
    list_all_notables inspect_passive_node list_all_uniques inspect_unique list_all_base_items
    inspect_base_item inspect_mod list_all_mods search_mods_by_stat get_mod_tiers
    validate_item_mods get_available_mods get_live_game_state get_game_config""".split()
)
# Side effects, a running PoB, the network, or (rank_damage_builds) ~20 s a run.
NOT_SWEPT = set(
    """setup_trade_auth search_trade_items pob_status pob_install_addon pob_get_passive_tree
    pob_get_build pob_load_build pob_get_calcs pob_attribute_damage pob_find_gear_upgrade
    pob_find_best_supports clear_cache report_error check_tree_freshness check_for_updates
    analyze_character compare_to_top_players import_poe_ninja_url get_pob_code health_check
    rank_damage_builds""".split()
)
PYTHON_ERROR = re.compile(
    r"Traceback|NoneType|has no attribute|not supported between|unsupported operand|KeyError"
    r"|unhashable|not subscriptable|not iterable|list index|slice indices|invalid literal"
    r"|could not convert|unterminated"
)
BAD_VALUES = {
    "string": ["", "   ", "zzqxj", "(((", "[", "%s{0}", "\N{SKULL}", "a" * 5000, None],
    "integer": [-1, 0, 10**12, None],
    "number": [-1, 0, 1.5, 10**12, None],
    "array": [[], [""], ["zzqxj"], ["("], [{}], None],
    "object": [{}, {"zz": None}, None],
    "boolean": [None],
}
VALID = {"string": "Fireball", "integer": 1, "number": 1, "array": ["Fireball"], "object": {}}
PAGED = [
    "list_all_supports",
    "list_all_spells",
    "list_all_keystones",
    "list_all_notables",
    "list_all_uniques",
    "list_all_base_items",
    "list_all_mods",
]


@pytest.fixture(scope="module")
def client():
    """(tools by name, call) on one initialized server; closed afterwards."""
    loop = asyncio.new_event_loop()
    run = loop.run_until_complete
    server = PoE2BuildOptimizerMCP()
    run(server.initialize())
    handlers = server.server.request_handlers
    listed = run(handlers[types.ListToolsRequest](types.ListToolsRequest(method="tools/list")))

    def call(name, arguments):
        params = types.CallToolRequestParams(name=name, arguments=arguments)
        request = types.CallToolRequest(method="tools/call", params=params)
        result = run(handlers[types.CallToolRequest](request)).root
        return "\n".join(getattr(part, "text", "") for part in result.content)

    yield {tool.name: tool for tool in listed.root.tools}, call
    run(server.cleanup())
    loop.close()


def _bad_calls(tool):
    """The empty call, then each argument in turn set to each bad value."""
    properties = tool.inputSchema.get("properties", {})
    base = {}
    for name in tool.inputSchema.get("required", []):
        spec = properties[name]
        base[name] = spec["enum"][0] if spec.get("enum") else VALID.get(spec.get("type"), "x")
    yield {}
    for name, spec in properties.items():
        for value in BAD_VALUES.get(spec.get("type"), [None, "x", -1]):
            yield {**base, name: value}


def test_every_tool_is_classified(client):
    """A new tool must be added to SWEPT, or to NOT_SWEPT if it has side effects."""
    tools, _ = client
    assert set(tools) - SWEPT - NOT_SWEPT == set()


def test_bad_values_never_leak_a_python_error(client):
    tools, call = client
    problems = []
    checked = 0
    for name, tool in tools.items():
        if name not in SWEPT:
            continue
        for arguments in _bad_calls(tool):
            text = call(name, arguments)
            checked += 1
            if not text.strip() or PYTHON_ERROR.search(text):
                problems.append((name, str(arguments)[:80], text[:120]))
    assert checked > 300
    assert not problems, f"{len(problems)} bad answers: {problems[:5]}"


@pytest.mark.parametrize("tool", PAGED)
def test_negative_paging_is_refused(client, tool):
    _, call = client
    assert "less than the minimum of 1" in call(tool, {"limit": -1})
    assert "less than the minimum of 0" in call(tool, {"offset": -1})


@pytest.mark.parametrize("tool", PAGED)
def test_huge_limit_returns_one_capped_page(client, tool):
    _, call = client
    text = call(tool, {"limit": 10**12})
    assert text == call(tool, {"limit": MAX_LIMIT})
    assert len(text) < 100_000


@pytest.mark.parametrize("tool", PAGED)
def test_declared_default_limit_is_the_real_one(client, tool):
    tools, call = client
    default = tools[tool].inputSchema["properties"]["limit"]["default"]
    assert call(tool, {}) == call(tool, {"limit": default})


def test_blank_filter_is_no_filter(client):
    _, call = client
    for tool in ("list_all_keystones", "list_all_notables"):
        assert call(tool, {"filter_stat": "   "}) == call(tool, {})


def test_every_shared_number_declares_its_minimum(client):
    tools, _ = client
    for tool in tools.values():
        for name, spec in tool.inputSchema.get("properties", {}).items():
            if name in MINIMUMS and spec.get("type") == "integer":
                assert "minimum" in spec, f"{tool.name}.{name}"
