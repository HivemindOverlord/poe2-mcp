"""Resolve the versions and variants of one PoB unique into plain item lines.

PoB (0.26+) marks unique lines with {version:N}, {variant:N} and {group:N}. An
item text that keeps those tags without the matching "Variant:" headers gets
every variant's bonus at once, or crashes PoB's item parser, so the choice is
made here and the tags are removed.

Data flow: raw lines of one Data/Uniques entry -> variant_choices() -> [(label, lines)]

Which line belongs to which choice follows PoB's Classes/Item.lua
(CheckModLineVariant, NormaliseVariantSelections; PoB 0.28.1, MIT).
"""

import re
from typing import Dict, List, Optional, Set, Tuple

_TAG = re.compile(r"\{(version|variant|group):([\d,]*)\}")
_NUMBER = re.compile(r"\d+")
# "Pre 0.4.0", "0.2.0", "Fire (Pre 0.2.1 )": how the unique was before a patch
_OLD = re.compile(r"\bPre \d|^\d+\.\d")
_SELECTION = (
    "Version:",
    "Variant:",
    "Selected ",
    "Has Alt Variant",
    "Allow Duplicate Variants",
)

Line = Tuple[Dict[str, Set[int]], str]  # (tags, text without them)


def _values(raw: List[str], prefix: str) -> List[str]:
    return [line[len(prefix) :].strip() for line in raw if line.startswith(prefix)]


def _first_number(raw: List[str], prefix: str) -> Optional[int]:
    found = [_NUMBER.search(value) for value in _values(raw, prefix)]
    return int(found[0].group()) if found and found[0] else None


def _split(line: str) -> Line:
    tags = {kind: {int(n) for n in _NUMBER.findall(ids)} for kind, ids in _TAG.findall(line)}
    return tags, _TAG.sub("", line).strip()


def _group_choices(raw: List[str], lines: List[Line]) -> List[Dict[int, int]]:
    """{group: variant} choices: PoB's default, then each group changed on its own."""
    options: Dict[int, List[int]] = {}
    for tags, _ in lines:
        for group in tags.get("group", ()):
            known = options.setdefault(group, [])
            known += [v for v in sorted(tags.get("variant", ())) if v not in known]
    default: Dict[int, int] = {}
    for value in _values(raw, "Selected Variant Group:"):
        group, variant = (int(n) for n in _NUMBER.findall(value)[:2])
        if variant in options.get(group, ()) and variant not in default.values():
            default[group] = variant
    for group in sorted(options):
        if group not in default:
            free = [v for v in sorted(options[group]) if v not in default.values()]
            if free:
                default[group] = free[0]
    choices = [default]
    for group in sorted(default):
        for variant in sorted(options[group]):
            if variant not in default.values():
                choices.append({**default, group: variant})
    return choices


def _variant_choices(raw: List[str], names: List[str]) -> List[Set[int]]:
    """Variant numbers that apply together, one set per item the player can own."""
    selected = _first_number(raw, "Selected Variant:")
    if _values(raw, "Has Alt Variant"):
        # Several variants at once (Mageblood, Morior Invictus): PoB's own default mix
        alternatives = [
            int(m.group(1))
            for line in raw
            if (m := re.match(r"Selected Alt Variant[A-Za-z ]*: (\d+)", line))
        ]
        return [{selected or len(names), *alternatives}]
    if "Current" in names:
        return [{names.index("Current") + 1}]
    live = [n for n, name in enumerate(names, 1) if not _OLD.search(name)]
    return [{n} for n in live] or [{len(names)}]


def variant_choices(raw: List[str]) -> List[Tuple[str, List[str]]]:
    """[(label, lines)]: the current version of the unique, once per variant.

    ``label`` names the variant and is "" when there is only one.
    """
    version = _first_number(raw, "Selected Version:") or len(_values(raw, "Version:"))
    names = _values(raw, "Variant:")
    lines = [_split(line) for line in raw if not line.startswith(_SELECTION)]
    lines = [(t, text) for t, text in lines if "version" not in t or version in t["version"]]

    def label(numbers: Set[int]) -> str:
        return " + ".join(names[n - 1] for n in sorted(numbers) if 0 < n <= len(names))

    out = []
    if any("group" in tags for tags, _ in lines):
        for choice in _group_choices(raw, lines):
            keep = [
                text
                for tags, text in lines
                if ("variant" not in tags and "group" not in tags)
                or any(choice.get(g) in tags.get("variant", ()) for g in tags.get("group", ()))
            ]
            out.append((label(set(choice.values())), keep))
    elif names:
        for numbers in _variant_choices(raw, names):
            keep = [t for tags, t in lines if "variant" not in tags or tags["variant"] & numbers]
            out.append((label(numbers), keep))
    else:
        out.append(("", [text for tags, text in lines if "variant" not in tags]))
    if len(out) == 1:
        out = [("", out[0][1])]
    return [(name, [line for line in keep if line]) for name, keep in out]
