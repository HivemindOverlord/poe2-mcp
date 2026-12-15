"""PoB build-XML version/identity attributes for PoE2 1.0.

Reconciled against PoB-PoE2 upstream (src/GameVersions.lua: liveTargetVersion
"0_1", latest tree "1_0"; PassiveTree.lua re-keys classes by integerId).
A Tree>Spec missing treeVersion silently loads on defaultTreeVersion "0_1".
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.pob.xml_generator import PoBXMLGenerator  # noqa: E402


def _generate(**overrides):
    data = {"class": "Monk", "ascendancy": "Martial Artist", "level": 90}
    data.update(overrides)
    data.setdefault("passives", {"hashes": [10, 20]})
    return ET.fromstring(PoBXMLGenerator().generate(data))


def test_build_target_version_is_pob_live_target():
    root = _generate()
    assert root.find("Build").get("targetVersion") == "0_1"


def test_every_spec_carries_1_0_tree_version():
    root = _generate()
    specs = root.findall("Spec") + root.findall("Tree/Spec")
    assert len(specs) == 2
    for spec in specs:
        assert spec.get("treeVersion") == "1_0"


def test_tree_spec_class_and_ascendancy_ids():
    spec = _generate().find("Tree/Spec")
    assert spec.get("classId") == "10"  # Monk integerId in TreeData/1_0
    assert spec.get("classInternalId") == "10"
    assert spec.get("ascendClassId") == "1"
    assert spec.get("ascendancyInternalId") == "Monk1"


def test_unknown_ascendancy_is_none():
    spec = _generate(ascendancy="").find("Tree/Spec")
    assert spec.get("ascendClassId") == "0"
    assert spec.get("ascendancyInternalId") == ""
