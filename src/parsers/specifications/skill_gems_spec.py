"""
Skill/support gem .datc64 spec (PoE2 1.0, mapped 2026-12-12).

Joins the gem item tables into one record per gem, purely from game files:

    skillgems ──BaseItemType──> baseitemtypes (display name)
       │ ──GemEffects[]──> gemeffects ──GrantedEffect──> grantedeffects
       │                      └─Tags[]──> gemtags (display tag names)
       └─GemLevelProgression──> itemexperienceperlevel (PlayerLevel per gem level)
    supportgems ──SkillGem──> skillgems

Column offsets below were read from the PoB2 1.0 Export/spec.lua column
order (whose computed widths match the 1.0 row sizes exactly for every
table here) and then verified against known rows (Fireball, Arc, Herald
of Ash, every support's IsSupport flag). The schema-fingerprint gate
(data/game/schema_fingerprints.json) fails loudly if any width moves.

Datc64 conventions (see docs/DATC64_FORMAT.md):
  * String  = u64 offset (relative to the 0xBB magic) to UTF-16LE text
  * Key     = 16 bytes: u64 row index (+ u64 unused); null = 0xFEFE...FE
  * List    = u64 count + u64 offset to the packed element array
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .granted_effects_spec import MAGIC, read_utf16_string

NULL_KEY = 0xFEFEFEFEFEFEFEFE

# table -> (expected 1.0 row size, {field: (offset, kind)})
#   kinds: str, key, i32, bool, f32, list_key, list_i32
LAYOUTS: Dict[str, tuple] = {
    "skillgems": (
        250,
        {
            "base_item_type": (0, "key"),
            "str": (16, "i32"),
            "dex": (20, "i32"),
            "int": (24, "i32"),
            "is_support": (61, "bool"),
            "gem_colour": (83, "i32"),
            "min_level_req": (87, "i32"),
            "gem_level_progression": (91, "key"),
            "gem_effects": (140, "list_key"),
            "tier": (177, "i32"),
            "support_tier": (203, "i32"),
        },
    ),
    "gemeffects": (
        146,
        {
            "id": (0, "str"),
            "name": (8, "str"),
            "granted_effect": (16, "key"),
            "description": (32, "str"),
            "secondary_support_name": (40, "str"),
            "tags": (48, "list_key"),
            "additional_granted_effects": (100, "list_key"),
            "spirit_gem": (116, "bool"),
        },
    ),
    "supportgems": (
        94,
        {"skill_gem": (0, "key"), "family": (28, "list_key"), "lineage": (44, "bool")},
    ),
    "supportgemfamily": (16, {"id": (0, "str"), "name": (8, "str")}),
    "activeskilltype": (24, {"id": (0, "str")}),
    "stats": (106, {"id": (0, "str")}),
    "grantedeffectstatsets": (
        125,
        {
            "id": (0, "str"),
            "constant_stats": (40, "list_key"),
            "label_type": (8, "key"),
            "constant_stat_values": (56, "list_i32"),
            "base_effectiveness": (72, "f32"),
            "incremental_effectiveness": (76, "f32"),
            "damage_incremental_effectiveness": (80, "f32"),
        },
    ),
    "grantedeffectstatsetsperlevel": (
        180,
        {
            "stat_set": (0, "key"),
            "gem_level": (16, "i32"),
            # Crit chance in hundredths of a percent (900 = 9.00%). Valid on a
            # skill's primary stat set; some secondary sets hold negative values.
            "crit_chance": (20, "i32"),
            # Per-level values of the float_stats below, paired by position
            # (base hit damage, damage per minute). Decoded from the 1.0 table
            # and reconciled against PoB: tests/test_skill_damage_datc64.py.
            "base_resolved_values": (28, "list_i32"),
            "additional_stat_values": (44, "list_i32"),
            "float_stats": (92, "list_key"),
            "additional_boolean_stats": (76, "list_key"),
            "additional_stats": (124, "list_key"),
            # Attack damage effectiveness: PoB's baseMultiplier = value/10000 + 1
            # (Export/Scripts/skills.lua @ 76a451c47). Ice Shot L1 -500 -> 0.95.
            "base_multiplier": (176, "i32"),
        },
    ),
    "gemtags": (64, {"id": (0, "str"), "name": (8, "str")}),
    "baseitemtypes": (365, {"id": (0, "str"), "name": (32, "str")}),
    "itemexperienceperlevel": (
        28,
        {"type": (0, "key"), "level": (16, "i32"), "player_level": (24, "i32")},
    ),
    "grantedeffects": (
        298,
        {
            "id": (0, "str"),
            "is_support": (8, "bool"),
            "support_types": (9, "list_key"),
            "add_types": (34, "list_key"),
            "exclude_types": (50, "list_key"),
            "cast_time": (76, "i32"),
            "active_skill": (80, "key"),
            "stat_set": (169, "key"),
            "additional_stat_sets": (185, "list_key"),
        },
    ),
    "grantedeffectsperlevel": (
        120,
        {
            "granted_effect": (0, "key"),
            "level": (16, "i32"),
            "cooldown": (28, "i32"),
            # % more/less attack speed for the skill; PoB applies
            # AttackRate * (1 + value/100) (Modules/CalcOffence.lua @ 76a451c47).
            "attack_speed_multiplier": (56, "i32"),
            "attack_time": (80, "i32"),
        },
    ),
    "activeskills": (
        348,
        {
            "id": (0, "str"),
            "display_name": (8, "str"),
            "description": (16, "str"),
            "skill_types": (64, "list_key"),
        },
    ),
    "grantedeffectlabels": (19, {"id": (0, "str"), "label": (8, "str")}),
    "modgrantedskills": (32, {"mod": (0, "key"), "skill_gem": (16, "key")}),
    "iteminherentskills": (33, {"base_item_type": (0, "key"), "skills": (16, "list_key")}),
    "mods": (693, {"id": (0, "str")}),
    "passiveskills": (
        500,
        {
            "id": (0, "str"),
            "node_id": (48, "u16"),
            "name": (50, "str"),
            "granted_skill": (305, "key"),
        },
    ),
}


# Stats whose per-level values are base damage (hit min/max, damage per minute)
DAMAGE_STAT_RE = re.compile(
    r"^(?:spell|secondary)_(?:minimum|maximum)_base_\w+_damage$"
    r"|^base_\w+_damage_to_deal_per_minute$"
)


class Datc64Table:
    """Minimal typed reader over one .datc64 table."""

    def __init__(self, path: Path, expected_row_size: Optional[int] = None):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        self.row_count = struct.unpack_from("<I", self.data, 0)[0]
        self.magic_pos = self.data.find(MAGIC)
        if self.magic_pos < 4:
            raise ValueError(f"{self.path.name}: no datc64 magic")
        self.row_size = (self.magic_pos - 4) // self.row_count if self.row_count else 0
        if expected_row_size is not None and self.row_size != expected_row_size:
            raise ValueError(
                f"{self.path.name}: row size {self.row_size} != spec {expected_row_size} "
                f"- layout changed, re-map skill_gems_spec.LAYOUTS"
            )

    def _base(self, row: int) -> int:
        return 4 + row * self.row_size

    def read(self, row: int, offset: int, kind: str):
        b = self._base(row) + offset
        d = self.data
        if kind == "i32":
            return struct.unpack_from("<i", d, b)[0]
        if kind == "u16":
            return struct.unpack_from("<H", d, b)[0]
        if kind == "f32":
            return struct.unpack_from("<f", d, b)[0]
        if kind == "bool":
            return d[b] == 1
        if kind == "str":
            return read_utf16_string(d, self.magic_pos, struct.unpack_from("<Q", d, b)[0]) or ""
        if kind == "key":
            v = struct.unpack_from("<Q", d, b)[0]
            return None if v == NULL_KEY or v >= 1 << 32 else v
        if kind in ("list_key", "list_i32"):
            count, off = struct.unpack_from("<QQ", d, b)
            if count == 0 or count > 4096:
                return []
            start = self.magic_pos + off
            if kind == "list_i32":
                return list(struct.unpack_from(f"<{count}i", d, start))
            return [struct.unpack_from("<Q", d, start + 16 * k)[0] for k in range(count)]
        raise ValueError(kind)

    def row(self, row: int, layout: Dict[str, tuple]) -> dict:
        return {name: self.read(row, off, kind) for name, (off, kind) in layout.items()}

    def rows(self, layout: Dict[str, tuple]) -> List[dict]:
        return [self.row(i, layout) for i in range(self.row_count)]


@dataclass
class GemRecord:
    """One gem item, joined across the gem tables."""

    skillgem_row: int
    base_item_id: str
    name: str
    is_support: bool
    requirements: Dict[str, int]
    tier: int
    gem_colour: int
    effects: List[dict] = field(default_factory=list)  # gemeffects rows (resolved)
    level_requirements: Dict[int, int] = field(default_factory=dict)  # gem level -> player level


class SkillGemTables:
    """Joined, read-only view over the 1.0 gem tables."""

    def __init__(self, balance_dir: Path):
        self.balance_dir = Path(balance_dir)
        self._tables: Dict[str, Datc64Table] = {}

    def table(self, name: str) -> Datc64Table:
        if name not in self._tables:
            size = LAYOUTS[name][0]
            self._tables[name] = Datc64Table(self.balance_dir / f"{name}.datc64", size)
        return self._tables[name]

    def _rows(self, name: str) -> List[dict]:
        return self.table(name).rows(LAYOUTS[name][1])

    def base_damage_by_effect_id(self) -> Dict[str, Dict[int, dict]]:
        """Per-level base damage and crit chance for each granted effect.

        Reads the effect's primary stat set in grantedeffectstatsetsperlevel:
        float_stats paired by position with base_resolved_values, keeping the
        damage stats (spell/secondary min/max base damage, damage per minute).
        Returns {effect_id: {gem_level: {"crit_chance": float|None,
        "base_damage": {stat_id: int}}}}; levels with neither are omitted.
        """
        stats = [r["id"] for r in self._rows("stats")]
        by_set: Dict[int, Dict[int, dict]] = {}
        for r in self._rows("grantedeffectstatsetsperlevel"):
            if r["stat_set"] is None:
                continue
            damage = {
                stats[k]: v
                for k, v in zip(r["float_stats"], r["base_resolved_values"])
                if k < len(stats) and DAMAGE_STAT_RE.search(stats[k])
            }
            # 0 means "no crit on this row": a few triggered skills take crit from
            # elsewhere (PoB gives them 7%), so only positive values are kept.
            crit = r["crit_chance"] / 100 if 0 < r["crit_chance"] <= 10000 else None
            if damage or crit:
                by_set.setdefault(r["stat_set"], {})[r["gem_level"]] = {
                    "crit_chance": crit,
                    "base_damage": damage,
                }
        out: Dict[str, Dict[int, dict]] = {}
        for ge in self._rows("grantedeffects"):
            levels = by_set.get(ge["stat_set"]) if ge["stat_set"] is not None else None
            if levels:
                out[ge["id"]] = levels
        return out

    def skill_effects(self) -> Dict[str, dict]:
        """Identity, stat sets and per-level values of every granted effect.

        Game files only. Joins grantedeffects -> activeskills (display name,
        description, skill types), -> grantedeffectstatsets (primary set then
        AdditionalStatSets, with labels and effectiveness), and per level
        grantedeffectstatsetsperlevel (crit, base damage, attack base
        multiplier per stat set) plus grantedeffectsperlevel (cooldown,
        attack speed multiplier, attack time). Zero / empty values are
        omitted so the output stays small.

        Returns {effect_id: {"row", "id", "is_support", "active_skill_id",
        "name", "description", "skill_types", "cast_time", "stat_sets": [...],
        "levels": {gem_level: {..., "sets": {set_index: {...}}}}}}.
        """
        ge = self._rows("grantedeffects")
        acts = self._rows("activeskills")
        types = [r["id"] for r in self._rows("activeskilltype")]
        stats = [r["id"] for r in self._rows("stats")]
        labels = self._rows("grantedeffectlabels")
        sets = self._rows("grantedeffectstatsets")

        per_set: Dict[int, Dict[int, dict]] = {}
        for r in self._rows("grantedeffectstatsetsperlevel"):
            if r["stat_set"] is None:
                continue
            entry: Dict[str, object] = {}
            damage = {
                stats[k]: v
                for k, v in zip(r["float_stats"], r["base_resolved_values"])
                if k < len(stats) and DAMAGE_STAT_RE.search(stats[k])
            }
            if damage:
                entry["base_damage"] = damage
            if 0 < r["crit_chance"] <= 10000:
                entry["crit_chance"] = r["crit_chance"] / 100
            if r["base_multiplier"]:
                entry["base_multiplier"] = round(r["base_multiplier"] / 10000 + 1, 4)
            if entry:
                per_set.setdefault(r["stat_set"], {})[r["gem_level"]] = entry

        per_level: Dict[int, Dict[int, dict]] = {}
        for r in self._rows("grantedeffectsperlevel"):
            if r["granted_effect"] is None:
                continue
            entry = {}
            if r["cooldown"]:
                entry["cooldown"] = r["cooldown"] / 1000
            if r["attack_speed_multiplier"]:
                entry["attack_speed_multiplier"] = r["attack_speed_multiplier"]
            if r["attack_time"]:
                entry["attack_time_ms"] = r["attack_time"]
            per_level.setdefault(r["granted_effect"], {})[r["level"]] = entry

        out: Dict[str, dict] = {}
        for i, g in enumerate(ge):
            act = acts[g["active_skill"]] if g["active_skill"] is not None else None
            name = act["display_name"] if act else ""
            set_ids = ([g["stat_set"]] if g["stat_set"] is not None else []) + list(
                g["additional_stat_sets"]
            )
            stat_sets = []
            levels: Dict[int, dict] = {lvl: dict(v) for lvl, v in per_level.get(i, {}).items()}
            for n, sid in enumerate(set_ids, start=1):
                if sid >= len(sets):
                    continue
                ss = sets[sid]
                lt = ss["label_type"]
                label = labels[lt]["label"] if lt is not None and lt < len(labels) else ""
                stat_sets.append(
                    {
                        "index": n,
                        "id": ss["id"],
                        # PoB labels an unlabelled set with the skill name.
                        "label": label or name or None,
                        "base_effectiveness": round(ss["base_effectiveness"], 4),
                        "incremental_effectiveness": round(ss["incremental_effectiveness"], 4),
                        "damage_incremental_effectiveness": round(
                            ss["damage_incremental_effectiveness"], 4
                        ),
                        "constant_stats": {
                            stats[k]: v
                            for k, v in zip(ss["constant_stats"], ss["constant_stat_values"])
                            if k < len(stats)
                        },
                    }
                )
                for lvl, v in per_set.get(sid, {}).items():
                    levels.setdefault(lvl, {}).setdefault("sets", {})[n] = v
            out[g["id"]] = {
                "row": i,
                "id": g["id"],
                "is_support": g["is_support"],
                "active_skill_id": act["id"] if act else None,
                "name": name,
                "description": act["description"] if act else "",
                "skill_types": (
                    [types[k] for k in act["skill_types"] if k < len(types)] if act else []
                ),
                "cast_time": g["cast_time"] / 1000 if g["cast_time"] else None,
                "stat_sets": stat_sets,
                "levels": {lvl: levels[lvl] for lvl in sorted(levels)},
            }
        return out

    def granted_skill_sources(self) -> Dict[str, List[dict]]:
        """Where each granted effect comes from, other than its own gem.

        {effect_id: [source, ...]} with source "type" one of:
          support  - a support gem's GemEffects.AdditionalGrantedEffects
                     (Doedre's Undoing -> Dark Consequences)
          gem      - an active gem's AdditionalGrantedEffects (a secondary
                     skill, e.g. a totem's or a minion's command skill)
          passive  - passiveskills.GrantedSkill (ascendancy notables)
          item_mod - modgrantedskills Mod -> SkillGem (unique item mods)
          base_item - iteminherentskills BaseItemType -> SkillGems
        The last three point at a skill gem; every effect of that gem is
        credited. Gems named [DNT...] / [UNUSED...] are skipped.
        """
        gems = self.gems()
        by_row = {g.skillgem_row: g for g in gems}
        out: Dict[str, List[dict]] = {}

        def add(effect_id: Optional[str], src: dict) -> None:
            if effect_id and src not in out.setdefault(effect_id, []):
                out[effect_id].append(src)

        def gem_effects(row: Optional[int]) -> List[str]:
            g = by_row.get(row) if row is not None else None
            return [e["granted_effect_id"] for e in g.effects] if g else []

        for g in gems:
            if not g.name or g.name.startswith("[") or not g.effects:
                continue
            for e in g.effects:
                for extra in e["additional_granted_effect_ids"]:
                    add(extra, {"type": "support" if g.is_support else "gem", "name": g.name})

        for p in self._rows("passiveskills"):
            for eid in gem_effects(p["granted_skill"]):
                add(
                    eid,
                    {
                        "type": "passive",
                        "name": p["name"],
                        "passive_id": p["id"],
                        "node_id": p["node_id"],
                    },
                )

        mods = self.table("mods")
        for r in self._rows("modgrantedskills"):
            if r["mod"] is None or r["mod"] >= mods.row_count:
                continue
            mod_id = mods.read(r["mod"], 0, "str")
            for eid in gem_effects(r["skill_gem"]):
                add(eid, {"type": "item_mod", "mod_id": mod_id})

        bit = self.table("baseitemtypes")
        for r in self._rows("iteminherentskills"):
            if r["base_item_type"] is None or r["base_item_type"] >= bit.row_count:
                continue
            base_name = bit.read(r["base_item_type"], 32, "str")
            for sg in r["skills"]:
                for eid in gem_effects(sg):
                    add(eid, {"type": "base_item", "name": base_name})
        return out

    def gems(self) -> List[GemRecord]:
        """Every skillgems row joined to its name, effects, tags and level reqs."""
        skillgems = self._rows("skillgems")
        gemeffects = self._rows("gemeffects")
        gemtags = self._rows("gemtags")
        ge = self._rows("grantedeffects")
        bit = self.table("baseitemtypes")
        bit_layout = LAYOUTS["baseitemtypes"][1]

        progression: Dict[int, Dict[int, int]] = {}
        for r in self._rows("itemexperienceperlevel"):
            if r["type"] is not None:
                progression.setdefault(r["type"], {})[r["level"]] = r["player_level"]

        out: List[GemRecord] = []
        for i, sg in enumerate(skillgems):
            if sg["base_item_type"] is None:
                continue
            base = bit.row(sg["base_item_type"], bit_layout)
            effects = []
            for e in sg["gem_effects"]:
                if e >= len(gemeffects):
                    continue
                gef = gemeffects[e]
                gid = gef["granted_effect"]
                effects.append(
                    {
                        "gem_effect_id": gef["id"],
                        "name": gef["name"],
                        "granted_effect_id": (
                            ge[gid]["id"] if gid is not None and gid < len(ge) else None
                        ),
                        "granted_effect_is_support": (
                            ge[gid]["is_support"] if gid is not None and gid < len(ge) else None
                        ),
                        "cast_time_ms": (
                            ge[gid]["cast_time"] if gid is not None and gid < len(ge) else None
                        ),
                        "additional_granted_effect_ids": [
                            ge[a]["id"] for a in gef["additional_granted_effects"] if a < len(ge)
                        ],
                        "tags": [gemtags[t]["id"] for t in gef["tags"] if t < len(gemtags)],
                        "tag_names": [
                            gemtags[t]["name"]
                            for t in gef["tags"]
                            if t < len(gemtags) and gemtags[t]["name"]
                        ],
                        "spirit_gem": gef["spirit_gem"],
                        "secondary_support_name": gef["secondary_support_name"] or None,
                    }
                )
            # PoB parity: level requirement is the running max of the gem's
            # ItemExperiencePerLevel.PlayerLevel (monotonic across levels).
            reqs: Dict[int, int] = {}
            prog = (
                progression.get(sg["gem_level_progression"])
                if sg["gem_level_progression"] is not None
                else None
            )
            running = 0
            for lvl in sorted(prog or {}):
                running = max(running, prog[lvl])
                reqs[lvl] = running
            out.append(
                GemRecord(
                    skillgem_row=i,
                    base_item_id=base["id"],
                    name=base["name"],
                    is_support=sg["is_support"],
                    requirements={"str": sg["str"], "dex": sg["dex"], "int": sg["int"]},
                    tier=sg["tier"],
                    gem_colour=sg["gem_colour"],
                    effects=effects,
                    level_requirements=reqs,
                )
            )
        return out


def load_skill_gem_tables(extracted_root: Path | str) -> SkillGemTables:
    root = Path(extracted_root)
    balance = root / "data" / "balance"
    if not balance.exists():
        balance = root / "Data" / "balance"
    return SkillGemTables(balance)
