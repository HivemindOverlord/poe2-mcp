# Game Data Extraction Pipeline

This document describes how `data/game/` is regenerated when a new PoE2 patch ships. It targets contributors who need to update game data and AI assistants helping with extraction work.

For the format of the binary files themselves, see `docs/DATC64_FORMAT.md`. For what the resulting datasets look like and where consumers read them, see `data/game/README.md`.

---

## 1. Pipeline overview

```
PoE2 Steam install (Bundles2/_.index.bin + .bundle.bin chunks)
            │
            │  scripts/extract_poe2_data.py
            │  (LibBundle3 .NET assembly via pythonnet)
            ▼
data/extracted/data/                                    [gitignored]
            │   raw .datc64 blobs, including:
            │     ├── balance/mods.datc64
            │     ├── passive_skill_tree/*.datc64
            │     ├── ascendancy.datc64
            │     ├── stats.datc64
            │     └── ...
            │
            │  scripts/extract_<dataset>_v2.py
            │  (per-dataset parser → JSON)
            ▼
data/game/<dataset>/<dataset>.json + metadata.json      [committed]
data/game/version.json                                  [committed]
```

`data/extracted/` is **gitignored** — raw binary blobs do not enter git. The structured JSON under `data/game/` is what ships to users.

## 2. Prerequisites (one-time)

Run `scripts/setup_game_data_extraction.py` to inventory / download:

- **LibBundle3 + LibGGPK3** (.NET assemblies, win-x64) into `tools/win-x64/`.
- Optionally: `BundleExporter.exe`, `ggpk-tool` (Rust), `poe-dat-export` (npm) — fallback paths if the .NET route fails.

Python:

```bash
pip install pythonnet>=3.0
```

You also need a .NET 6+ runtime installed on the host. The pipeline does NOT use .NET Framework 4 — see [§5 Gotchas](#5-gotchas) for why.

The PoE2 Steam install is located by checking common paths and the `POE2_PATH` environment variable. Default search list (see `find_poe2_bundles2()` in `scripts/extract_poe2_data.py`):

```
C:\Program Files (x86)\Steam\steamapps\common\Path of Exile 2\Bundles2
C:\Program Files\Steam\steamapps\common\Path of Exile 2\Bundles2
D:\Steam\steamapps\common\Path of Exile 2\Bundles2
D:\SteamLibrary\steamapps\common\Path of Exile 2\Bundles2
```

## 3. Stage 1 — raw extraction (`extract_poe2_data.py`)

```bash
python scripts/extract_poe2_data.py
```

What it does:

1. Sets `pythonnet.set_runtime("coreclr")` **before** importing `clr` — must happen at process start.
2. Loads `tools/win-x64/LibBundle3.dll` via `clr.AddReference`.
3. Constructs `DriveBundleFactory(Bundles2/)` and `Index(_.index.bin, parsePaths=False, factory)`.
4. Calls `index.ParsePaths()` (lenient mode) separately, then `index.BuildTree(ignoreNullPath=True)`.
5. Walks to the `Data` subtree and calls `index.Extract(data_node, out_dir, None)`.
6. Output lands in `data/extracted/data/...`.

Fallback path (if pythonnet doesn't work): the script can launch `tools/win-x64/VisualGGPK3.exe` for manual extraction via GUI — `extract_with_subprocess()` in the same file.

## 4. Stage 2 — per-dataset extractors

Each dataset has its own `scripts/extract_<dataset>_v2.py` that consumes the raw blobs under `data/extracted/` and writes JSON into `data/game/<dataset>/`. The `_v2` suffix marks these as rewrites against the **current** `src/parsers/specifications/` API — older `extract_*.py` siblings (no `_v2`) import symbols that no longer exist.

The shipped per-dataset extractors (all gitignored under `scripts/extract_*.py`):

| Dataset | Extractor | Source blob | Output |
|---|---|---|---|
| `stats` | `extract_stats_v2.py` | `balance/stats.datc64` | `data/game/stats/` |
| `mods` | `extract_mods_datc64_v2.py` (+ `extract_mod_spawn_tags.py`) | `balance/mods.datc64`, `balance/tags.datc64` | `data/game/mods/` + `data/poe2_mods_extracted.json` |
| `passive_tree` | `extract_passive_tree_v2.py` | `balance/passiveskills.datc64` + `metadata/passiveskillgraph.psg` + `.csd` | `data/game/passive_tree/`, `data/psg_passive_nodes.json`, `data/merged_passive_tree.json` |
| `ascendancies` | `extract_ascendancies_v2.py` (+ `extract_passive_tree_v2.py` for nodes) | `balance/ascendancy.datc64` | `data/game/ascendancies/` |
| `support_gems` | `extract_gems_datc64_v3.py` | `balance/skillgems`, `gemeffects`, `supportgems`, `grantedeffects*` | `data/game/support_gems/` |
| `skill_gems` | `extract_skill_gems_v2.py` (PoB view) + `extract_gems_datc64_v3.py` (datc64 overlay of level req / cost / spirit) | PoB2 `Gems.lua` + `Skills/*.lua`, `balance/grantedeffectsperlevel` | `data/game/skill_gems/` |
| `skill_gems` (support rules) | `extract_support_rules_v1.py` | `balance/gemeffects`, `grantedeffects`, `activeskills` | `data/game/skill_gems/support_rules.json` |
| `stat_descriptions` | `extract_stat_descriptions.py`, `extract_per_skill_stat_descriptions.py` | `data/statdescriptions/**/*.csd` | `data/game/stat_descriptions/` |
| `mods` (rules) | `extract_mod_rules_v1.py` (after `mods.json` and `spawn_tags.json`) | `balance/mods`, `modfamily`, `tags` + `metadata/items/**/*.it` + `.csd` | `data/game/mods/mod_rules.json` |
| `base_items` | `extract_base_items_v1.py` | `balance/baseitemtypes.datc64` | `data/game/base_items/` |
| `base_items` (tooltip details) | `extract_base_item_details_v1.py` (after `base_items` and `mods`) | `balance/iteminherentskills`, `itemspirit`, `flasks`, `componentcharges`, `utilityflaskbuffs`, `buffdefinitions` + `.csd` | `data/game/base_items/base_item_details.json` |
| `uniques` | `extract_uniques_data.py` | `balance/uniquestashlayout`, `words` + PoB oracle mod text | `data/game/uniques/` |
| `keywords` | `extract_keyword_popups_v1.py` | `balance/keywordpopups.datc64` (in-game term definitions) | `data/game/keywords/` |

Stage 1 for 1.0 used `scripts/extract_balance_tables_v1.py` (the in-tree `ooz` `bun_extract_file.exe`; it gets all 1,105 tables, whereas LibBundle3 got only a partial set) plus three extra `bun_extract_file extract-files --regex` passes, for `^data/statdescriptions/.*\.csd$`, `^metadata/.*\.psg$` and `^metadata/items/.*\.it$`. Then regenerate `data/game/schema_fingerprints.json` and diff it against the previous baseline.

Each extractor:

1. Reads the raw `.datc64` (header → rows → magic → data section, see `docs/DATC64_FORMAT.md`).
2. Uses the spec in `src/parsers/specifications/<dataset>_spec.py` to interpret fixed-width row fields.
3. Resolves variable-length data (UTF-16 strings, lists) from the data section using table-section pointers.
4. Writes structured JSON.
5. Writes `metadata.json` with: `dataset`, `filename`, `patch_version`, `extracted_at` (UTC ISO 8601), `source_file`, `source_bytes`, `source_row_count`, `source_row_size`, `extractor`, `record_count`, `sha256` of the output, plus dataset-specific `schema_notes`.

After all per-dataset extractors run, **regenerate `data/game/version.json`** with the new `data_revision`, `released_as` tag, `extracted_at`, and per-dataset `record_count` summary.

## 5. Gotchas

These are non-obvious failure modes that have bitten the pipeline before. Read before re-extracting.

### CoreCLR runtime must be set before `clr` import

```python
import pythonnet
pythonnet.set_runtime("coreclr")  # <-- BEFORE any `import clr` anywhere
```

Default pythonnet uses .NET Framework 4.0, which can't load LibBundle3 (built against .NET 6+ with Default Interface Methods). Symptom: `TypeLoadException` on `clr.AddReference(LibBundle3.dll)`.

### `parsePaths=True` throws on 0.5 index

LibBundle3 v2.7.2 AND v2.7.5 both raise `"Parsing path failed for 5 files"` when the `Index` constructor is called with `parsePaths=True` against the 0.5 `_.index.bin`. Workaround:

```python
index = Index(str(index_path), False, factory)  # parsePaths=False
try:
    index.ParsePaths()  # lenient mode
except Exception:
    pass  # 5 files unparseable — covered by ignoreNullPath below
root = index.BuildTree(True)  # ignoreNullPath=True
```

### Path drift in 0.5 — `balance/` subdir added

In 0.5, `mods.datc64` moved from `data/extracted/data/mods.datc64` to `data/extracted/data/balance/mods.datc64`. Per-dataset extractors built before 0.5 will fail to find their source blob. If you write a new sub-extractor, walk the extracted tree rather than hardcoding the historic flat path.

### 1.0 inserts columns mid-row: don't assume appends

In 1.0, `mods` gained a 16-byte list column **inserted at offset 238** (677→693). `grantedeffects` gained a byte inserted at @33 (297→298). `passiveskills` *lost* a list at @119 and appended 29 bytes (487→500). `grantedeffectsperlevel` only appended an int (116→120). Always verify offsets by diffing rows for ids present in both versions, and cross-check against PoB's `src/Export/spec.lua` (as an oracle only). 1.0 also **renumbered `stats.datc64`**: from row 196 on, only 307 rows keep their 0.5 id. Never reuse a cached row→stat_id map across patches.

### Row size growth — `mods.datc64` 661 → 677 bytes in 0.5

Patch 0.5 added Runeforging mod columns, bumping each row from 661 to 677 bytes. `parse_mod_row` in `src/parsers/specifications/mods_spec.py` was relaxed from `len(row) != MOD_ROW_SIZE` to `len(row) < MOD_ROW_SIZE` to accept the wider rows while still rejecting truncated ones. Any spec change in a future patch needs the same treatment.

### Ascendancy `display_name` lives at offset 44

Earlier extractor versions used a heuristic ("longest string in the row's pointed-to data") to pick display name, which incorrectly surfaced art-asset paths and flavor text. The canonical display name is at fixed offset 44 in the ascendancy row — `extract_ascendancies_v2.py` uses that and the result is clean across all 37 rows. Don't reinvent the heuristic.

### Mods stat_ids are inline-resolved

As of `data-v0.5.0-r5`, every non-empty stat entry in `data/game/mods/mods.json` carries a resolved `stat_id` string inline (cross-referenced from `data/game/stats/`). Consumers MUST NOT need a separate `stats.json` load just to resolve stat-key references on mods. New extractors should preserve this property.

## 6. Lifecycle when a patch ships

1. **Steam patches the install.** Verify by checking the mtime on `Bundles2/_.index.bin`.
2. **Re-run stage 1** (`scripts/extract_poe2_data.py`) — populates / refreshes `data/extracted/data/`.
3. **Re-run each per-dataset stage 2 extractor** — overwrites `data/game/<dataset>/{<dataset>.json, metadata.json}`.
4. **Update `data/game/version.json`** — bump `data_revision`, set new `released_as` (e.g. `data-v0.5.0-r6`), update `patch_version` / `patch_name` / `patch_released` if it's a new patch, refresh per-dataset `record_count` / notes. Set `steam_build_id` to the `buildid` in `steamapps/appmanifest_2694490.acf`: a small patch keeps poe.ninja's tree tag, and this number is what tells users that their game is newer than the data. Point `POB_REPO`, `POB2_CLONE_DIR` and `extract_skill_gems_rich.py --pob-clone` at a PoB commit exported from the *same* patch, or the oracle tests report real balance changes as mismatches.
5. **Diff review.** Sanity-check record-count deltas vs the patch notes (a patch that added 200 mods should bump `mods.record_count` by roughly that much; a 100-mod drop is a red flag).
6. **Update `data/game/README.md`** — the "Current status" table should match `version.json`.
7. **Tests:** `pytest tests/test_game_data.py` — catches obvious shape/manifest drift (e.g., `stats.json` count not matching `version.json`).
8. **Commit** as one logical change. Users get the update on `git pull` (source installs) or `pip install --upgrade poe2-mcp` (pip installs).

## 7. What's NOT in this pipeline

- **Game assets** (PNG/DDS/audio/3D models) — out of scope. We ship structured data only, matching the boundary PoB / poeDB / poe.ninja / mobalytics have operated within for years.
- **Character / build data** — fetched live from poe.ninja, never extracted from local game files.
- **Trade-API data** — separate flow, requires GGG OAuth (currently blocked, see `search_trade_items` notes).
- **PoB2 skill/gem data** — sourced from the PathOfBuilding-PoE2 community repo, not from `.datc64`. The `skill_gems` dataset extractor port is pending; PoB2 upstream shipped 0.5 `Gems.lua` + `tree.lua` on 2026-05-29 (patch day).

---

## See also

- `CLAUDE.md` — "Data Source Policy" (the binding rule)
- `docs/DATC64_FORMAT.md` — binary format reference
- `data/game/README.md` — consumer-facing layout reference
- `data/game/version.json` — authoritative dataset summary
- `src/data/game_data.py` — Python accessor for everything in `data/game/`
