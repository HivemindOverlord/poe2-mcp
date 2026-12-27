"""Text behind the server's MCP resources and prompts.

A client puts a whole resource into the conversation, so each one is a compact
index of names from the 1.0 game data; details come from the lookup tools.

Data flow: resources/list, resources/read, prompts/list, prompts/get
           -> handlers in mcp_server.py -> functions here -> data providers.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional

import mcp.types as types

try:
    from .data.fresh_data_provider import get_fresh_data_provider
    from .data.game_data import get_version
    from .data.item_search import EQUIPMENT_CLASSES
except ImportError:
    from src.data.fresh_data_provider import get_fresh_data_provider
    from src.data.game_data import get_version
    from src.data.item_search import EQUIPMENT_CLASSES

MARKDOWN = "text/markdown"

RESOURCES = [
    types.Resource(
        uri="poe2://game-data/items",
        name="Base Items",
        description="Names of every equipment base type, by item class",
        mimeType=MARKDOWN,
    ),
    types.Resource(
        uri="poe2://game-data/passives",
        name="Keystones and Notables",
        description="Every keystone with its effect, and the names of all notables",
        mimeType=MARKDOWN,
    ),
    types.Resource(
        uri="poe2://game-data/skills",
        name="Skill and Support Gems",
        description="Names of every skill gem by type, and of all support gems",
        mimeType=MARKDOWN,
    ),
]

_BUILD_HELP = (
    "Path of Building share code, or the path to a saved build (.xml, or .txt holding the code)"
)

PROMPTS = [
    types.Prompt(
        name="analyze_build",
        description="Review a build: defences, damage, passives, and what to fix first",
        arguments=[types.PromptArgument(name="build", description=_BUILD_HELP, required=True)],
    ),
    types.Prompt(
        name="optimize_for_goal",
        description="Find the changes that move a build towards one goal",
        arguments=[
            types.PromptArgument(
                name="goal",
                description="What to improve, e.g. boss damage, survivability, mana",
                required=True,
            ),
            types.PromptArgument(
                name="build",
                description=_BUILD_HELP + ". Leave empty to use the build open in PoB",
                required=False,
            ),
        ],
    ),
]


# --- resources ---------------------------------------------------------------


def _document(title: str, groups: Dict[str, Iterable[str]], more: str) -> str:
    """A heading, where to look up details, and one line of names per group."""
    patch = (get_version() or {}).get("patch_version", "unknown")
    lines = [f"# {title} (patch {patch})", "", more]
    for group in sorted(groups):
        names = sorted(set(groups[group]))
        lines += ["", f"## {group} ({len(names)})", "", "; ".join(names)]
    return "\n".join(lines) + "\n"


def _is_placeholder(name: Optional[str]) -> bool:
    return not name or "DNT" in name or "UNUSED" in name.upper()


def _items() -> str:
    groups: Dict[str, List[str]] = defaultdict(list)
    for item in get_fresh_data_provider().get_all_base_items().values():
        if item.get("item_class") in EQUIPMENT_CLASSES and not _is_placeholder(item.get("name")):
            groups[item.get("item_class_name") or item["item_class"]].append(item["name"])
    return _document(
        "Equipment base types", groups, "Use `inspect_base_item` for the stats of a base."
    )


def _passives(resolver: Any) -> str:
    keystones = ["# Keystones", ""]
    for node in sorted(resolver.get_all_keystones(), key=lambda n: n.name):
        keystones.append(f"- **{node.name}**: {'; '.join(node.stats).replace(chr(10), ' ')}")
    groups: Dict[str, List[str]] = defaultdict(list)
    for node in resolver.get_all_notables():
        if not _is_placeholder(node.name):
            groups[node.ascendancy or "Main tree"].append(node.name)
    notables = _document("Notables", groups, "Use `inspect_passive_node` for what a notable does.")
    return "\n".join(keystones) + "\n\n" + notables


def _skills() -> str:
    provider = get_fresh_data_provider()
    groups: Dict[str, List[str]] = defaultdict(list)
    for gem in provider.get_all_active_skills().values():
        if not _is_placeholder(gem.get("display_name")):
            groups[gem.get("gem_type") or "Other"].append(gem["display_name"])
    for gem in provider.get_all_support_gems().values():
        name = gem.get("gem_name") or gem.get("display_name")
        if not _is_placeholder(name):
            groups["Support gems"].append(name)
    return _document(
        "Skill and support gems",
        groups,
        "Use `inspect_spell_gem` for skills and `inspect_support_gem` for supports.",
    )


def read_resource(uri: str, passive_tree_resolver: Any) -> str:
    """Return a resource's text. Raises ValueError with a readable reason."""
    if uri == "poe2://game-data/items":
        return _items()
    if uri == "poe2://game-data/skills":
        return _skills()
    if uri == "poe2://game-data/passives":
        if passive_tree_resolver is None:
            raise ValueError("The passive tree data is missing. Run `health_check`.")
        return _passives(passive_tree_resolver)
    raise ValueError(f"Unknown resource: {uri}. Known: {', '.join(str(r.uri) for r in RESOURCES)}")


# --- prompts -----------------------------------------------------------------


def _import_step(build: str) -> str:
    """How to load the build the user gave, naming the right import_pob input."""
    if build.startswith("<"):
        field = "pob_xml"
    elif build.lower().strip("\"'").endswith((".xml", ".txt")):
        field = "pob_file_path"
    elif "://" in build:
        return (
            f"The user gave a link: {build}\nThis server can't open build links. Ask for the "
            "share code from Path of Building (Import/Export Build > Generate), then load it "
            "with `import_pob`."
        )
    else:
        field = "pob_code"
    return (
        "Load the build with `import_pob`. Its reply has a build id: pass that as `build_id` to the "
        f"other tools instead of repeating the build. Pass this as `{field}`:\n\n{build}"
    )


def _live_pob_step(build: str) -> str:
    """How to get measured numbers for this build, not for another open one."""
    if not build:
        return "Get its totals with `pob_get_calcs`"
    return (
        "Call `pob_status`. If Path of Building is connected, ask me before loading this build "
        "into it with `pob_load_build`, because that replaces the build I have open. Once it is "
        "loaded, get its totals with `pob_get_calcs`. Without it, give no damage totals beyond "
        "the ones saved in the build"
    )


_RULES = (
    "Look up anything you name (gems, uniques, passives, mods) with the inspect tools instead "
    "of relying on memory, and check support gems with `validate_support_combination`. Say "
    "which numbers are measured and which are estimates."
)


def _analyze_build(build: str) -> str:
    return f"""Review my Path of Exile 2 build.

1. {_import_step(build)}
2. Pass its `build_id` to `validate_build_constraints` for resistances and Spirit, and to `reconcile_defensive_stats` for the biggest hits I can take.
3. {_live_pob_step(build)}. `pob_attribute_damage` shows what each part of the build adds.
4. Look up my keystones and main skill if you are unsure what they do.

{_RULES}

Finish with: what the build does well, its problems with the worst first, and the three changes to make first."""


def _optimize_for_goal(goal: str, build: str) -> str:
    load = (
        _import_step(build)
        if build
        else "Call `pob_status`, then `pob_get_build` for the build open in Path of Building. If "
        "it isn't connected, ask me for a share code and load it with `import_pob`."
    )
    return f"""Improve my Path of Exile 2 build. Goal: {goal}

1. {load}
2. Note the current numbers that matter for the goal, so changes can be compared with them.
3. {_live_pob_step(build)}. For damage goals, `pob_attribute_damage` shows what matters, `pob_find_gear_upgrade` tests items for one slot, and `pob_find_best_supports` tests support gems once the gear is settled.
4. For defence goals, use `validate_build_constraints` and `reconcile_defensive_stats` to find the weakest damage type, and `find_stat_sources` for where to get what is missing.

{_RULES}

Finish with a short list of changes, best first, each with what it gains and what it costs me."""


def get_prompt(name: str, arguments: Optional[Dict[str, str]]) -> types.GetPromptResult:
    """Fill in a prompt. Raises ValueError with a readable reason."""
    prompt = next((p for p in PROMPTS if p.name == name), None)
    if prompt is None:
        raise ValueError(f"Unknown prompt: {name}. Known: {', '.join(p.name for p in PROMPTS)}")
    given = {k: str(v).strip() for k, v in (arguments or {}).items() if v is not None}
    for argument in prompt.arguments or []:
        if argument.required and not given.get(argument.name):
            raise ValueError(f"{name} needs `{argument.name}`: {argument.description}")
    if name == "analyze_build":
        text = _analyze_build(given["build"])
    else:
        text = _optimize_for_goal(given["goal"], given.get("build", ""))
    message = types.PromptMessage(role="user", content=types.TextContent(type="text", text=text))
    return types.GetPromptResult(description=prompt.description, messages=[message])
