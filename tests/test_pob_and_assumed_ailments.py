"""PoB settings can assume ailments a build never inflicts, and gems have lines without a number."""

import asyncio

import pytest

from src.gem_wording import switches
from src.mcp_server import PoE2BuildOptimizerMCP
from src.optimizer.support_search import all_supports
from src.optimizer.support_validation import load_rule_data
from src.pob import assumed_ailments as ailments

GLOVES = "Rarity: UNIQUE\nPlaguefinger\nWrap\n{range:0.5}Cannot inflict Elemental Ailments"


def build(*ticked: str, item: str = "Rarity: RARE\nPlain\nWrap", worn: str = "1") -> str:
    inputs = "".join(f'<Input name="conditionEnemy{name}" boolean="true"/>' for name in ticked)
    return (
        '<PathOfBuilding2><Config activeConfigSet="2">'
        '<ConfigSet id="1"><Input name="conditionEnemyShocked" boolean="true"/></ConfigSet>'
        f'<ConfigSet id="2">{inputs}<Input name="conditionCritRecently" boolean="true"/>'
        f'</ConfigSet></Config><Items activeItemSet="1"><Item id="1">{item}</Item>'
        f'<ItemSet id="1"><Slot name="Gloves" itemId="{worn}"/></ItemSet></Items></PathOfBuilding2>'
    )


def measure(xml: str) -> dict:
    """100 DPS, +50 against chilled enemies, and an amulet that adds 60 while they are ignited."""
    dps = 100 + 50 * ("Chilled" in xml)
    return {"CombinedDPS": dps + 60 * ("Yoke" in xml and "Ignited" in xml)}


def test_only_the_active_settings_count():
    assert ailments.assumed(build("Chilled")) == ["conditionEnemyChilled"]
    assert ailments.assumed(build()) == [] and ailments.note(build()) == ""
    assert ailments.assumed("not xml") == [] and ailments.assumed("<PathOfBuilding2/>") == []


def test_only_ailments_are_switched_off():
    left = ailments.without(build("Chilled", "Bleeding"))
    assert "Chilled" not in left and "Bleeding" not in left and "conditionCritRecently" in left
    assert "Bleeding" in ailments.without(build("Chilled", "Bleeding"), ["conditionEnemyChilled"])


def test_gear_that_rules_an_ailment_out_is_named():
    text = ailments.note(build("Bleeding", "Chilled", item=GLOVES))
    assert "always bleeding and chilled" in text
    assert "Plaguefinger says" in text and "cannot make the enemy chilled itself" in text
    assert "Plaguefinger" not in ailments.note(build("Chilled", item=GLOVES, worn="0"))
    assert "Plaguefinger" not in ailments.note(build("Bleeding", item=GLOVES))


def test_a_gain_that_needs_an_ailment_is_measured_without_it():
    xml = build("Chilled", "Ignited")
    found = ailments.compare(measure, xml, {"Yoke": xml.replace("Plain", "Yoke")})
    assert found["dps"] == 100 and found["alone"] == {"ignited": 150, "chilled": 100}
    text = "\n".join(ailments.format_comparison(found, 150, {"Yoke": 40.0}))
    assert "100 DPS (-33.3%)" in text and "Yoke: +40.0% becomes +0.0%" in text
    assert "ignited +0.0%, chilled -33.3%" in text


def test_nothing_is_said_or_measured_without_a_reason():
    def never(xml):
        raise AssertionError("no measurement needed")

    assert ailments.compare(never, build(), {"Yoke": build()}) == {}
    assert ailments.elemental_share(never, build("Bleeding")) == 0
    assert ailments.elemental_share(never, build("Chilled", item=GLOVES)) == 0
    same = ailments.compare(measure, build("Bleeding"), {})
    assert ailments.format_comparison(same, 100, {}) == []


def test_supports_that_stop_the_ailment_the_damage_needs_are_known():
    assert ailments.elemental_share(measure, build("Chilled")) == pytest.approx(1 / 3)
    supports = all_supports(load_rule_data())
    assert {n for n, s in supports.items() if s.blocks_ailments} >= {
        "Elemental Focus",
        "Elemental Confluence",
    }
    assert not supports["Elemental Armament II"].blocks_ailments
    assert not supports["Controlled Destruction"].blocks_ailments
    assert supports["Controlled Destruction"].drawbacks


@pytest.fixture(scope="module")
def ask():
    server = PoE2BuildOptimizerMCP()
    loop = asyncio.new_event_loop()
    loop.run_until_complete(server.initialize())
    yield lambda tool, **args: loop.run_until_complete(server.handle_call_tool(tool, args))[0].text
    loop.run_until_complete(server.cleanup())
    loop.close()


@pytest.mark.parametrize(
    "gem, line",
    [
        ("Elemental Focus", "Supported Skills cannot inflict Elemental Ailments"),
        ("Controlled Destruction", "Supported Skills cannot deal Critical Hits"),
        ("Pure Brutality", "Supported Skills deal no Elemental Damage"),
        ("Fork", "Projectiles from Supported Skills Fork"),
    ],
)
def test_gem_lines_without_a_number_are_shown(ask, gem, line):
    assert line in ask("inspect_support_gem", support_name=gem)


def test_gem_lines_without_a_number_can_be_searched(ask):
    assert "Controlled Destruction" in ask("find_stat_sources", query="cannot deal critical hits")


def test_a_stat_with_a_value_per_level_is_no_switch():
    stat_set = {
        "stats": ["damage", "on"],
        "levels": [{"1": 9, "actorLevel": 1}],
        "constantStats": [["fixed", 2]],
    }
    assert switches(stat_set) == {"on": 1}
    assert switches({**stat_set, "levels": {"1": {"1": 9}}}) == {"on": 1}  # some records
    assert switches({}) == {}
