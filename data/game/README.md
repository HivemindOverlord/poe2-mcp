# `data/game/` — Canonical PoE2 Game Data

This directory is the **repo-as-source-of-truth** for game data the MCP consumes at runtime. Each dataset lives in its own folder. Both `git pull` and `pip install poe2-mcp` deliver this data to users — no separate download step, no GitHub Releases zip lifecycle.

## Layout

```
data/game/
├── version.json                  # Global manifest: patch version, datasets, revisions
├── schema_fingerprints.json      # Per-table .datc64 geometry baseline (1,107 tables, 1.0.1)
├── README.md                     # This file
├── mods/                         # 18,770 mods (1.0.1) — stat_ids inline-resolved; spawn_tags.json
├── stats/                        # 30,201 stat IDs (1.0 renumbered rows — always resolve here)
├── passive_tree/                 # 10,953 passiveskills rows (5,631 graph nodes, 38 keystones)
├── ascendancies/                 # 37 rows / 27 active (Duelist + Shadow return); nodes.json
├── support_gems/                 # 708 supports (datc64-sourced, with stat effects)
├── skill_gems/                   # 1,246 gems (PoB view + datc64 cost/spirit/level overlay); v2 = PoB oracle view
├── stat_descriptions/            # 27 top-level .csd families + 823 per-skill files
├── base_items/                   # 5,891 base item types (NEW; [DNT] rows excluded)
├── gameconstants/                # 261 engine constants (Id, Value, Divisor); src/data/game_constants.py
└── uniques/                      # 511 uniques (mod text rendered from game files; mod membership from PoB Export)
```

Each dataset folder has at minimum a data JSON and a `metadata.json` describing what's inside, when it was extracted, and a SHA-256 for integrity. The `record_count` and per-dataset notes in the global `version.json` are the authoritative summary; the layout block above is informational.

## How to use this data from code

Import the canonical paths from `src/data/game_data.py` rather than hardcoding strings:

```python
from src.data.game_data import MODS_JSON, PASSIVE_TREE_JSON
import json

mods = json.loads(MODS_JSON.read_text(encoding="utf-8"))
tree = json.loads(PASSIVE_TREE_JSON.read_text(encoding="utf-8"))
```

That way the layout can move without touching every caller.

## Data policy

**All data in this directory is extracted exclusively from the maintainer's licensed PoE2 install** via the in-repo extraction pipeline (`scripts/extract_poe2_data.py` → per-dataset sub-extractors). **No third-party wiki / scraped data is bundled here.** See `CLAUDE.md` "Data Source Policy" for the full rule.

We ship **structured data** (mods, tree nodes, gem effects, stats) only. We do **NOT** ship **game assets** (images, audio, models, textures). This is the same boundary PoB / poeDB / poe.ninja / mobalytics have operated within for years.

## Lifecycle

When a patch ships:

1. HivemindMinion runs `scripts/extract_poe2_data.py` against the patched local Steam install (extracts `.datc64` blobs to `data/extracted/` — that subdirectory stays gitignored; raw blobs don't enter git).
2. Per-dataset sub-extractors transform the relevant `.datc64` files into JSON and write them here under `data/game/{dataset}/`.
3. `metadata.json` and the global `version.json` are regenerated with fresh extraction timestamps, record counts, and SHA-256s.
4. The diff is reviewed and committed. Users get the update on next `git pull` (source installs) or next `pip install --upgrade poe2-mcp` (pip installs).

The previous GitHub Releases zip distribution model (`src/data/data_distributor.py`, `scripts/publish_data_release.py` from PR #66) is now redundant for the canonical path and will be repurposed or removed in a follow-up — it stays no-op-functional in the meantime.

## Current status — 1.0.1

Prepared as `data-v1.0.1-1` (extracted 2026-12-26 from Steam build 27643583). Every dataset is 1.0.1-fresh; `steam_build_id` in `version.json` lets `health_check` say when the installed game is newer; see `version.json` for per-dataset counts and notes.

| Dataset | 0.5 | 1.0 |
|---|---|---|
| `mods` | 16,788 | 18,697 |
| `stats` | 27,013 | 30,149 |
| `passive_tree` | 9,605 | 10,948 |
| `ascendancies` (active) | 23 | 27 |
| `support_gems` | 680 | 706 |
| `skill_gems` | 965 | 1,244 |
| `stat_descriptions` | 16,533 | 18,472 |
| `base_items` | — | 5,855 |
| `uniques` | — | 514 |
