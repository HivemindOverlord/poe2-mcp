"""PoE2 1.0 class x ascendancy matrix across every tool path that carries a class.

One row per playable identity: the 27 active 1.0 ascendancies plus each of the
10 base classes unascended (37 rows). Every row runs four paths end to end
through the real MCP dispatcher (``handle_call_tool``), with only the network
mocked:

  passive_tree  - ascendancy resolvers agree on the base class; the ascendancy's
                  node set is present; ``inspect_passive_node`` resolves one of
                  its notables; base classes have a class-start node.
  pob_export    - ``export_pob`` produces a PoB 1.0 code (PathOfBuilding2 root,
                  Tree>Spec classId / ascendClassId / ascendancyInternalId) for
                  both the canonical shape and poe.ninja's "class = ascendancy
                  name" shape, and it round-trips through ``import_pob``'s parser.
  ninja_lookup  - a poe.ninja charModel (class = ascendancy name, real
                  pathOfBuildingExport) normalises to the right class/ascendancy
                  and ``analyze_character`` reports it.
  build_compare - ``compare_to_top_players`` filters the ladder by the name
                  poe.ninja uses (ascendancy when ascended, base class otherwise)
                  and renders the comparison.

Expected ids come from game data, not from the code under test:
  * ascendancy rows: data/game/ascendancies/ascendancies.json (ascendancy.datc64
    row order). PoB's ascendClassId is the 1-based position among the class's
    active rows; ascendancyInternalId is the row id ("Witch3b").
  * class ids: characters.datc64 row index (pinned below; verified 2026-12-12
    against PoB TreeData/1_0 integerId, which is the same number).
"""

from __future__ import annotations

import base64
import json
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.api import poe_ninja_ladder  # noqa: E402
from src.mcp_server import PoE2BuildOptimizerMCP  # noqa: E402
from src.pob.importer import PoBImporter  # noqa: E402

GAME = PROJECT_ROOT / "data" / "game"

# characters.datc64 row index == PoB 1.0 class integerId (Marauder 0 and
# Templar 5 are not playable in 1.0).
CLASS_INTEGER_IDS = {
    "Witch": 1,
    "Ranger": 2,
    "Duelist": 3,
    "Shadow": 4,
    "Warrior": 6,
    "Sorceress": 7,
    "Huntress": 8,
    "Mercenary": 9,
    "Monk": 10,
    "Druid": 11,
}


def _load_roster():
    raw = json.loads((GAME / "ascendancies" / "ascendancies.json").read_text(encoding="utf-8"))
    rows = raw["ascendancies"]
    rows = list(rows.values()) if isinstance(rows, dict) else rows
    rows = sorted(rows, key=lambda r: r["row_index"])
    active = [r for r in rows if not r["is_unused"]]
    expected = {}
    for r in active:
        position = [a["id"] for a in active if a["base_class"] == r["base_class"]].index(r["id"])
        expected[r["display_name"]] = {
            "base": r["base_class"],
            "ascend_class_id": position + 1,
            "internal_id": r["id"],
        }
    bases = sorted({r["base_class"] for r in active})
    return expected, bases


ASCENDANCY_EXPECTED, BASE_CLASSES = _load_roster()
ROWS = [(info["base"], asc) for asc, info in ASCENDANCY_EXPECTED.items()] + [
    (base, None) for base in BASE_CLASSES
]
ROW_IDS = [asc or f"{base} (unascended)" for base, asc in ROWS]

ASC_NODES = json.loads((GAME / "ascendancies" / "nodes.json").read_text(encoding="utf-8"))
TREE_NODES = json.loads((GAME / "passive_tree" / "tree.json").read_text(encoding="utf-8"))["nodes"]


def test_roster_is_the_1_0_roster():
    """27 active ascendancies over 10 classes, Duelist/Shadow included."""
    assert len(ASCENDANCY_EXPECTED) == 27
    assert sorted(BASE_CLASSES) == sorted(CLASS_INTEGER_IDS)
    for asc in ("Master at Arms", "Knight", "Assassin", "Infiltrator"):
        assert asc in ASCENDANCY_EXPECTED
    for asc in ("Spirit Walker", "Martial Artist", "Abyssal Lich"):
        assert asc in ASCENDANCY_EXPECTED


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(scope="module")
async def mcp():
    instance = PoE2BuildOptimizerMCP()
    await instance.initialize()
    return instance


async def _call(mcp, tool, args):
    out = await mcp.handle_call_tool(tool, args)
    return out[0].text


def _decode(code: str) -> ET.Element:
    raw = base64.b64decode(code.replace("-", "+").replace("_", "/"))
    return ET.fromstring(zlib.decompress(raw).decode("utf-8"))


def _code_from_export_text(text: str) -> str:
    assert "Path of Building Code:" in text, text[:300]
    return text.split("Path of Building Code:\n", 1)[1].split("\n", 1)[0].strip()


def _sample_notable(asc: str):
    nodes = ASC_NODES["ascendancy_nodes"][asc]
    for nid, node in nodes.items():
        if node["kind"] == "notable":
            return int(nid), node
    raise AssertionError(f"{asc} has no notable")


def _char_payload(base: str, asc, *, ninja_shape: bool) -> dict:
    """Character data as the export_pob tool receives it."""
    data = {"name": "MatrixTest", "level": 92}
    data["passive_tree"] = [_sample_notable(asc)[0]] if asc else []
    if ninja_shape and asc:
        data["class"] = asc  # poe.ninja puts the ascendancy name in `class`
    else:
        data["class"] = base
        if asc:
            data["ascendancy"] = asc
    return data


def _expected_spec(base: str, asc) -> dict:
    if asc:
        info = ASCENDANCY_EXPECTED[asc]
        return {
            "classId": str(CLASS_INTEGER_IDS[base]),
            "ascendClassId": str(info["ascend_class_id"]),
            "ascendancyInternalId": info["internal_id"],
        }
    return {
        "classId": str(CLASS_INTEGER_IDS[base]),
        "ascendClassId": "0",
        "ascendancyInternalId": "",
    }


# ---------------------------------------------------------------------------
# Path 1: passive tree
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("base,asc", ROWS, ids=ROW_IDS)
async def test_passive_tree_path(mcp, base, asc):
    if asc is None:
        starts = [n for n in TREE_NODES.values() if base in (n.get("class_start") or [])]
        assert starts, f"no class-start node for {base}"
        return

    from src.parsers.ascendancy_resolver import AscendancyResolver
    from src.parsers.passive_tree_resolver import PassiveTreeResolver

    assert AscendancyResolver().get_base_class(asc) == base
    assert (PassiveTreeResolver().get_class_for_ascendancy(asc) or "").lower() == base.lower()
    nodes = AscendancyResolver().get_ascendancy_nodes(asc)
    assert nodes, f"no nodes for {asc}"
    assert not any(n.name.upper().startswith(("DNT", "[DNT")) for n in nodes)

    node_id, node = _sample_notable(asc)
    for args in ({"node_id": node_id}, {"node_id": str(node_id)}, {"node_name": node["name"]}):
        text = await _call(mcp, "inspect_passive_node", args)
        assert node["name"] in text, (args, text[:400])
        assert "not found" not in text.lower()[:200], args


def test_abyssal_lich_swap_nodes():
    """Abyssal Lich = 13 overrides of Lich graph nodes (ascendancypassiveskilloverrides)."""
    abyssal = ASC_NODES["ascendancy_nodes"]["Abyssal Lich"]
    lich = ASC_NODES["ascendancy_nodes"]["Lich"]
    assert len(abyssal) == 13
    assert all(str(n["replaces"]) in lich for n in abyssal.values())
    assert {"Rupture the Flesh", "Umbral Well", "Unwilling Offering", "Steward of Kulemak"} <= {
        n["name"] for n in abyssal.values()
    }


def test_blood_mage_cut_content_is_off_graph():
    blood_mage = ASC_NODES["ascendancy_nodes"]["Blood Mage"]
    assert "53403" not in blood_mage  # DNT Risen Flesh
    assert "13254" not in blood_mage  # dead-end Minion Damage leading to it
    cut = ASC_NODES["ascendancy_off_graph_nodes"]["Blood Mage"]
    assert cut["53403"]["cut_content"] and cut["13254"]["cut_content"]


# ---------------------------------------------------------------------------
# Path 2: PoB export (+ import round trip)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ninja_shape", [False, True], ids=["canonical", "ninja-shape"])
@pytest.mark.parametrize("base,asc", ROWS, ids=ROW_IDS)
async def test_pob_export_path(mcp, base, asc, ninja_shape):
    text = await _call(
        mcp, "export_pob", {"character_data": _char_payload(base, asc, ninja_shape=ninja_shape)}
    )
    code = _code_from_export_text(text)
    root = _decode(code)
    assert root.tag == "PathOfBuilding2"

    build = root.find("Build")
    assert build.get("className") == base
    assert build.get("ascendClassName") == (asc or "None")
    assert build.get("targetVersion") == "0_1"

    spec = root.find("Tree/Spec")
    assert spec is not None
    for attr, value in _expected_spec(base, asc).items():
        assert spec.get(attr) == value, (attr, spec.get(attr), value)
    assert spec.get("treeVersion") == "1_0"

    imported = PoBImporter().import_build_sync(code)
    assert imported["class"] == base
    assert imported["ascendancy"] == asc


async def test_export_pob_rejects_unknown_class(mcp):
    text = await _call(mcp, "export_pob", {"character_data": {"class": "Fisherman"}})
    assert "Unknown class 'Fisherman'" in text
    text = await _call(
        mcp, "export_pob", {"character_data": {"class": "Witch", "ascendancy": "Titan"}}
    )
    assert "Titan is a Warrior ascendancy" in text


def test_import_unascended_pob_none():
    """Real PoB exports write ascendClassName="None" for unascended characters."""
    xml = (
        '<PathOfBuilding2><Build level="12" className="Shadow" ascendClassName="None"'
        ' targetVersion="0_1"/></PathOfBuilding2>'
    )
    code = base64.b64encode(zlib.compress(xml.encode())).decode()
    assert PoBImporter().import_build_sync(code)["ascendancy"] is None


# ---------------------------------------------------------------------------
# Path 3: poe.ninja character lookup
# ---------------------------------------------------------------------------


def _ninja_char_model(base: str, asc) -> dict:
    from src.pob.xml_generator import PoBXMLGenerator

    export = PoBXMLGenerator().generate_pob_code(_char_payload(base, asc, ninja_shape=False))
    # base64 (not URL-safe) like poe.ninja serves it
    export = export.replace("-", "+").replace("_", "/")
    return {
        "charModel": {
            "name": "MatrixTest",
            "account": "Matrix-0001",
            "level": 92,
            "class": asc or base,
            "league": "Conquerors of Wraeclast",
            "pathOfBuildingExport": export,
            "defensiveStats": {"life": 3200, "energyShield": 900},
        }
    }


@pytest.mark.parametrize("with_pob_export", [True, False], ids=["pob-export", "fields-only"])
@pytest.mark.parametrize("base,asc", ROWS, ids=ROW_IDS)
async def test_ninja_lookup_path(mcp, monkeypatch, base, asc, with_pob_export):
    raw = _ninja_char_model(base, asc)
    if not with_pob_export:
        raw["charModel"]["pathOfBuildingExport"] = ""
    normalised = mcp.char_fetcher._normalize_character_data(raw, "Matrix-0001", "MatrixTest")
    assert normalised["class"] == base
    assert (normalised.get("ascendancy") or None) == asc

    monkeypatch.setattr(mcp.char_fetcher, "get_character", AsyncMock(return_value=normalised))
    text = await _call(
        mcp,
        "analyze_character",
        {"account": "Matrix-0001", "character": "MatrixTest", "league": "Conquerors of Wraeclast"},
    )
    assert "Character Fetch Failed" not in text
    assert base in text, text[:600]
    if asc:
        assert asc in text, text[:600]


# ---------------------------------------------------------------------------
# Path 4: build compare (ladder)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("base,asc", ROWS, ids=ROW_IDS)
async def test_build_compare_path(mcp, monkeypatch, base, asc):
    raw = _ninja_char_model(base, asc)
    normalised = mcp.char_fetcher._normalize_character_data(raw, "Matrix-0001", "MatrixTest")
    monkeypatch.setattr(mcp.char_fetcher, "get_character", AsyncMock(return_value=normalised))

    seen = []
    ladder_class = asc or base
    rows = [
        {
            "name": f"Top{i}",
            "account": f"Acct-{i}",
            "class": ladder_class,
            "level": 100 - i,
            "life": 5000,
            "energyshield": 1000,
            "ehp": 40000,
            "dps": 1_000_000,
        }
        for i in range(3)
    ]

    async def fake_top_builds(self, league_slug, class_name=None, sort="level"):
        seen.append(class_name)
        return rows

    monkeypatch.setattr(poe_ninja_ladder.LadderClient, "top_builds", fake_top_builds)
    monkeypatch.setattr(poe_ninja_ladder.LadderClient, "close", AsyncMock(return_value=None))

    text = await _call(
        mcp,
        "compare_to_top_players",
        {"account_name": "Matrix-0001", "character_name": "MatrixTest"},
    )
    assert seen and seen[0] == ladder_class, seen
    assert "Top-Player Comparison" in text, text[:500]
    assert "Top0" in text
