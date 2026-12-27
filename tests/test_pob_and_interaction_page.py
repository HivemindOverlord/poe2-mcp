"""
The web Interaction Explorer: which support fits which skill.

The page never loaded: it hung on "Loading". Its data said that every support works on every skill. For 61% of the pairs that is wrong by the
game's own rules, 317 skills were missing, and most supports had names from before 1.0. The MCP
tools offered 48 supports that no player can get, such as "Coming Soon".
"""

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.support_validation import load_rule_data, validate_support_rules

ROOT = Path(__file__).parent.parent
WEB = ROOT / "web"
PAGE = json.loads((WEB / "static/data/skill_support_interactions.json").read_text(encoding="utf-8"))
SKILLS = {skill["name"]: skill for skill in PAGE["skills"]}
SUPPORTS = {support["name"]: support for support in PAGE["supports"]}


def page_verdicts(setups):
    """Per setup (skill, supports): the supports that fit, and the pairs that conflict."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    module = (WEB / "src/lib/supportRules.js").as_uri()
    code = f"""
        import {{ fittingSupports, sameFamily }} from '{module}';
        import {{ readFileSync }} from 'node:fs';
        const page = JSON.parse(readFileSync('static/data/skill_support_interactions.json'));
        const find = (list, name) => list.find((gem) => gem.name === name);
        const setups = JSON.parse(readFileSync(0));
        console.log(JSON.stringify(setups.map(([skill, names]) => {{
            const supports = names.map((name) => find(page.supports, name));
            const fitting = fittingSupports(find(page.skills, skill), supports);
            return [
                supports.filter((s) => fitting.has(s.id)).map((s) => s.name),
                supports.flatMap((a, i) => supports.slice(i + 1)
                    .filter((b) => sameFamily(a, b)).map((b) => [a.name, b.name])),
            ];
        }})));"""
    done = subprocess.run(
        [node, "--input-type=module", "-e", code],
        input=json.dumps(setups),
        capture_output=True,
        encoding="utf-8",
        cwd=WEB,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_page_and_tool_agree():
    """Random setups of one to six supports: the page says what the MCP tool says."""
    pick = random.Random(58)
    skills = [name for name in SKILLS if "(any)" not in name]
    setups = [
        [pick.choice(skills), pick.sample(sorted(SUPPORTS), pick.randint(1, 6))]
        for _ in range(1500)
    ]
    outcomes = set()
    for (skill, names), (fitting, conflicts) in zip(setups, page_verdicts(setups)):
        result = validate_support_rules(names, [skill])
        wrong = {entry["support"] for entry in result["incompatible"]}
        assert set(fitting) == set(names) - wrong, (skill, names)
        assert [tuple(pair) for pair in conflicts] == result["conflicts"], (skill, names)
        outcomes |= {("fits", bool(fitting)), ("conflict", bool(conflicts))}
    assert len(outcomes) == 4  # the sample held every kind of answer


def test_a_support_can_let_another_one_in():
    """Found by search, so the case stays valid when the data changes."""
    adding = [s["name"] for s in PAGE["supports"] if s.get("add")]
    assert adding
    pairs = [[first, second] for first in adding for second in SUPPORTS if first != second]
    alone = {
        names[0] for names, _ in page_verdicts([["Arc", [name]] for name in SUPPORTS]) if names
    }
    together = page_verdicts([["Arc", pair] for pair in pairs])
    assert any(set(names) - alone for names, _ in together)


def test_pages_with_runes_turn_them_on():
    """The site has runes off. Without the option the page hung on "Loading" from the first day."""
    assert "runes: false" in (WEB / "svelte.config.js").read_text(encoding="utf-8")
    for path in (WEB / "src").rglob("*.svelte"):
        text = path.read_text(encoding="utf-8")
        assert "$state" not in text or "<svelte:options runes={true} />" in text, path.name


def test_page_data_is_current():
    from scripts.build_web_skill_supports_v1 import build

    assert build() == PAGE, "run scripts/build_web_skill_supports_v1.py"


@pytest.mark.parametrize("name", ["Coming Soon", "Aftershock III", "Styrn's Anthem"])
def test_supports_without_a_gem_are_not_offered(name):
    assert name not in SUPPORTS
    result = validate_support_rules([name], ["Earthquake"])
    assert not result["valid"] and "players cannot get" in result["reason"]
    assert name not in load_rule_data().suggest_supports(name[:6], limit=50)


@pytest.mark.asyncio
async def test_tools_name_only_supports_players_can_get():
    server = PoE2BuildOptimizerMCP()
    listed = set()
    more = True
    while more:
        arguments = {"limit": 200, "offset": len(listed), "format": "compact"}
        reply = await server.handle_call_tool("list_all_supports", arguments)
        page = json.loads(reply[0].text)
        listed |= {gem["n"] for gem in page["results"]}
        more = page["meta"]["has_more"]
    assert listed == {f"{name} Support" for name in SUPPORTS}

    missing = await server.handle_call_tool("inspect_support_gem", {"support_name": "Coming Soon"})
    real = await server.handle_call_tool("inspect_support_gem", {"support_name": "Aftershock II"})
    assert "Not in the game" in missing[0].text
    assert "Not in the game" not in real[0].text
