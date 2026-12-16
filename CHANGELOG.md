# Changelog

All notable changes to this project will be documented in this file.
Format based on Path of Building changelog style, adapted for MCP tooling.

> **Community Project**: This is an independent, fan-made project built out of love for Path of Exile 2. Not affiliated with or endorsed by Grinding Gear Games.

---

## Unreleased

--- MCP Tools ---
* Fix `list_all_spells` sorting: `sort_by=dps` was ignored and `sort_by=base_damage` sorted on a hardcoded 0, so both returned alphabetical order. They now rank by level-20 base damage from the game files, list each spell's hit range, DoT and base DPS, and label the ranking as raw gem damage, not real DPS
* Fix `list_all_spells` ignoring `min_damage`
* Update `validate_support_combination` to use only game data. Two supports now conflict only when they share a `gem_family` in `support_gems.json`, so Concentrated Area + Magnified Area II is valid (40 of 80 swept 1.0 builds use Concentrated Area, and one runs both). Remove the PoE1-era hardcoded pairs and the name-pattern damage-type warnings, which flagged Swift Affliction on Flameblast and Brutality on Dagger Stab
* Add `active_skill` / `active_skills` to `validate_support_combination` (`spell_name` is still accepted). Each support must pass its `exclude_skill_types` and `require_skill_types` against the skill's game skill types plus the types other supports add, evaluated as in PoB `doesTypeExpressionMatch`. Spell Cascade on Guillotine and Minion Mastery on Arc are now rejected. Supports on minion skills that fail only the skill's own types are marked unverified, because minion skill types are not extracted yet. When a skill name also matches monster or minion skills in `skill_gems_v2.json`, only the player effects count
* Fix `validate_support_combination` accepting unknown gem names: unknown supports and skills are errors with close-name suggestions, and every verdict names the data field it comes from
* Fix `list_all_supports` `sort_by=damage_multiplier` doing nothing: it now sorts by the product of each support's listed `damage_+%_final` stats and shows that multiplier
* Fold diacritics in support name matching for validation and the gem synergy calculator (Oisin's Oath finds Oisín's Oath)
* Update `calculate_character_dps` to read spell base damage from the game files, summing every hit damage type, and falls back to the PoB snapshot only for skills without it
* Fix the live PoB bridge timing out whenever PoB was in the background or minimized: PoB only runs `OnFrame`, where the bridge reads requests, while its render window gets messages. `PoBClient` now posts `WM_MOUSEMOVE` to that window during each command and for 1.5 s after it (Windows only, no focus change, works minimized), so PoB no longer has to be the active window
* Fix `find_stat_sources` finding no ascendancy nodes in a normal checkout: it now reads the git-tracked 1.0 `data/game/ascendancies/nodes.json` (27 ascendancies, notables, smalls and off-graph choice options) and keeps the untracked pre-0.5 `all_ascendancies.json` only as a fallback
* Update `import_pob` to keep Path of Building's own results: every `<PlayerStat>`/`<MinionStat>` (CombinedDPS, TotalEHP, max hits, resistances, Spirit...) under `stats.player`, labelled "as last calculated by PoB at export"; it returned a placeholder note before
* Update `import_pob` to mark PoB's main skill (`main_socket_group`, each group's `is_main`, `main_active_skill`, `main_skill` summary) and record jewel socket placement (`slot` "Jewel <node>", `socket_node_id`), the active item set and weapon set, flask/charm active flags, weapon-set tree nodes and attribute/variant overrides
* Add item- and jewel-granted keystones to `import_pob` (`keystones.from_items`, e.g. Whispers of Doom on Windscream, a mutated Chaos Inoculation) next to the tree keystones
* Add a quest-reward warning to `import_pob`: when PoB's config saves quest rewards as off, its stats leave out up to +100 Spirit, +10% to each elemental resistance, +20 Life and 5% increased Life and Mana (rewards per PoB `Data/QuestRewards.lua`)
* Update `validate_build_constraints` to take `import_pob` output directly and a `quests_completed` option; Spirit or resistance gaps that the unconfigured quest rewards would close are MEDIUM instead of CRITICAL/HIGH, and a run where nothing could be checked says "Nothing validated"
* Remove the `validate_build_constraints` "300 + 50 x level" Life+ES rule (no game source; it flagged 32/37 measured endgame builds); Life/ES, PoB max hits and TotalEHP are now reported without a threshold
* Update `reconcile_defensive_stats` to take `import_pob` output (`pob_build`) and compare max hit per damage type like-for-like with PoB: no evasion or block, unreserved life, ES (half against chaos), Ward, and mana under Mind Over Matter; PoB's composite TotalEHP is shown, not compared. Fix its stale poe.ninja/analyze_character description
* Fix `export_pob` crashing on `import_pob` output ("cannot serialize None") and dropping every tree node, ascendancy node and item; import -> export -> import now keeps the tree, jewel sockets, weapon-set nodes, attribute choices, items and slots, skill groups and gems, the main skill, typed config inputs and notes
* Add gemless granted skills to `inspect_spell_gem`: skills granted by supports (Dark Consequences from Doedre's Undoing, Doom Blast from Impending Doom, Plague Burst), secondary skills of active gems, and their sources. Each skill shows a Granted By section naming the support, gem, ascendancy node or unique item
* Fix `inspect_spell_gem` returning `Error: 0` for Doom Blast and Plague Burst (dict-shaped stat-set levels were indexed with integers)
* Add a `level` argument to `inspect_spell_gem`
* Show base damage for every stat set in `inspect_spell_gem`, with damage over time per second (Essence Drain's 455/s DoT at level 20 was hidden), and show attack damage effectiveness and attack speed per level for attacks
* Add `include_granted` and `gem_types` to `list_all_spells`: list granted skills labelled with their source, and list attacks or other skill kinds. Attacks show their level-20 base multiplier and attack speed. An unknown `gem_types` value returns an error listing the known kinds, and filters that match nothing no longer fall back to the legacy skill file
* Show the skill a support grants in `inspect_support_gem` (`grants_skills`)
* Update `inspect_passive_node` for ascendancy nodes: name the ascendancy and base class, list the options of multiple-choice nodes (Implanted Gems, Brew Concoction, Bannerlord, Formative Years...), show the Abyssal Lich version of Lich nodes it swaps, and say "stats not extracted (data gap)" instead of "No stats" when the game row has stats we cannot render
* Update `list_all_notables` to show the ascendancy and choice options, and to match `filter_stat` against option text (Implanted Gems is now found by "Intelligence requirement")
* Add an optional `ascendancy` argument to `analyze_passive_tree`; `analyze_character` passes the character's ascendancy, so an Abyssal Lich's swapped Lich nodes resolve to the Abyssal Lich text (Rupture the Flesh, Physical, not Rupture the Soul, Chaos)
* Update `inspect_unique` to warn when a unique's mod list conflicts with live 1.0 items (lines on live items but not in the list, list lines never seen, other base), to show variant pools in their own section, the observed base and mods of uniques with no membership list (Prism of Belief, Heart of the Well, Agnar...), runeforged/runemastered bases seen live, and alternate names

--- Docker ---
* Add a `Dockerfile` and `.dockerignore` to run the MCP server in a container over stdio (`docker run -i --rm poe2-mcp`), as a non-root user, with the latest game-data bundle built in (`--build-arg FETCH_DATA=0` to skip)
* Add `scripts/docker_smoke_test.py`, which sends the MCP `initialize` handshake and `tools/list` to the image
* Add a CI job that builds the image and runs the smoke test
* Document client setup, settings, local-file mounts and the data volume in the README

--- Infrastructure ---
* Add `async with PoE2BuildOptimizerMCP() as srv` for scripts that embed the server: it initializes and always runs `cleanup()`, so the aiosqlite worker thread no longer keeps the process alive after `asyncio.run()` returns
* Ship `data/game/**` in the pip wheel: package-data only listed `data/*.json`, and the data release carries just the `CANONICAL_FILES`, so pip installs had no 1.0 passive tree, gems, stats, stat descriptions, ascendancies or keywords (#210)
* Add `scripts/collect_unique_live_text_v1.py`, which aggregates unique tooltip text from a folder of PoB build XML (no character, account or item ids), strips Runemastered/Runeforged base prefixes, and writes `live_item_observations.json`
* Add `--extracted` to `extract_passive_tree_v2.py` and `extract_uniques_data.py`, so a worktree can regenerate from another checkout's extracted game files

--- Licensing ---
* Relicense from MIT to GNU AGPL v3 or later (AGPL-3.0-or-later), copyright Porter Tech LLC. Earlier releases (v1.0.0 on PyPI, GitHub releases up to `data-v1.0.0-1`) stay available under MIT
* Add `NOTICE` with the copyright, the Grinding Gear Games fan-project disclaimer, the contribution policy and third-party notices (Path of Building Community data, early MIT contributions)
* Update README badge and license section, CONTRIBUTING, `pyproject.toml` license and classifier, `src/__init__.py`, MCPB manifest, web and PoB addon metadata

--- Database ---
* Add per-level `base_damage` and game-sourced `crit_chance` to `skill_gems.json`, read from `grantedeffectstatsetsperlevel.datc64` (newly decoded columns: crit @20, resolved values @28, float stats @92). Reconciled against the PoB oracle: 9,960 values match, 277 are PoB's monster-level multiplier form, 2 differ (a monster Fireball), and no player skill differs. Crit chance matches 4,281/4,281
* Add `data/game/skill_gems/granted_skills.json`: 258 gemless granted skills from the game files (`grantedeffects`, `activeskills`, `gemeffects.AdditionalGrantedEffects`, `passiveskills.GrantedSkill`, `modgrantedskills`, `iteminherentskills`), with per-level base damage, crit, cost and cooldown. Damage matches the PoB oracle 3,560/3,560 and crit 1,327/1,327
* Add `granted_by` to 301 `skill_gems.json` records (item-, ascendancy- and base-item-granted skills) and `grants_skills` to every `support_gems.json` record
* Add per-level `base_multiplier`, `attack_speed_multiplier`, `attack_time_ms`, `stat_set_damage` and `stat_set_base_multiplier` to `skill_gems.json` from `grantedeffectstatsetsperlevel` @176 and `grantedeffectsperlevel` @56/@80. Reconciled against the PoB oracle: base multiplier 12,764/12,764, later-stat-set base multiplier 6,184/6,184, attack speed 4,777/4,777, cooldown 7,646/7,646, later-stat-set damage 4,960 match, 11 PoB multiplier form, 2 differ (one Djinn minion skill). Later stat sets are paired with PoB's by label, since PoB drops the game's Hidden sets
* Replace `skill_gems.json` `stat_sets` with game-file stat sets (labels, effectiveness, constant stats). The PoB-Lua extractor had emitted `{index: N}` placeholders that hid every stat set after the first
* Add multiple-choice options to the passive tree: `passiveskills.datc64` @419 is a VariantType key into `passiveskillvarianttypes`, and `passiveskillvariants.datc64` lists each type's option rows. 720 nodes gain `options` (15 ascendancy notables, the rest attribute and atlas nodes); option rows carry `choice_of`. `stats_source` is now `datc64+csd`, `choice_options`, `data_gap` or `none`; no allocatable ascendancy notable is left empty
* Add multiple-choice options to the passive tree: `passiveskills.datc64` @419 is a VariantType key into `passiveskillvarianttypes`, and `passiveskillvariants.datc64` lists each type's option rows. 720 nodes gain `options` (15 ascendancy notables, the rest attribute and atlas nodes); option rows carry `choice_of`. `stats_source` is now `datc64+csd`, `choice_options`, `data_gap` or `none` (a choice option with no stats, such as The Grand Heist's Maligaro's Perfection, which grants an item the row does not link, is `data_gap`); no allocatable ascendancy notable is left empty
* Add `ascendancy_overrides` (Lich graph nodes Abyssal Lich swaps), `shared_with_ascendancies` and an `ascendancy_variants` map (Abyssal Lich plays on the Lich graph) to `tree.json`, `nodes.json` and `psg_passive_nodes.json`
* Strip leading "• " bullets from passive stat lines (31 lines in `tree.json`, Infiltrator targets)
* Fix unique variant labels leaking into mod text (`[Equipment]`, `[Level: ...]`): variant lines move to `variant_mods` with a `variant_rule` (Sunsplinter rolls one from each of two groups)
* Fix zero-crossing unique rolls rendering as "(-20-20)% reduced": they now name both ends ("20% reduced to 20% increased Charm Charges gained")
* Add a live-item check to `uniques.json`: `live_check` and `possibly_stale` per record from `data/game/uniques/live_item_observations.json` (tooltip text of 519 unique items in 80 live 1.0 builds; names, bases and mod lines only). 34 records are flagged (Doedre's Tenure, Coward's Legacy, Windscream, Apron of Emiran, Mageblood...), 74 agree. Observed text is never merged into `mods`
* Set the base of uniques with no membership list from live items (`base_source: live_item_observation`), e.g. Prism of Belief and Heart of the Well (Diamond), Agnar (Vampiric Longsword), and describe their observed mod pool matched to 1.0 game mods (`observed_mod_pool`, e.g. Prism: `UniqueJewelSpecificSkillLevelBonus1`). Candidate mods are ranked by a mod id naming the unique (`UniqueHeart*` for Heart of the Well), then by a roll range that covers the observed value; with no covering range the observed line is shown and `range_matches` is false
* Fix unique names to the `words.datc64` Text2 spelling where live items (Byrnabas, was Brynabas; Reverie; Eshtera's Path) or the membership layer (Safrin's Resolve, Zaida's Longevity, The Road Warrior) use it. The stash spelling stays as `alternate_names`, and `inspect_unique` accepts either

--- Knowledge ---
* Rewrite the Runic Ward entry from the 1.0 game definition (`keywordpopups.datc64`): it only absorbs damage that would take Life to 0, regenerates 5% per second by default, prevents Culling on monsters, and comes from Runeforging at the Verisium Anvil. Replaces the 0.5 placeholder
* Point `ward` at Runic Ward; the old entry described PoE1 Expedition Ward, which contradicts 1.0
* Fix `get_formula` crit: the default Critical Damage Bonus is +100% (game definition), not 150%. Rewrite the entry with the crit-chance formula, Lucky, Bifurcated and Inevitable rules and a corrected reference table; drop the PoE1-only Elemental Overload note
* Add `get_formula` entries `penetration` (Hit vs DoT resistance, Exposure) and `area` (Area of Effect to radius)
* Show a Sources section in `get_formula`: each cited entry names the game table, or the PoB file, function and commit it was ported from
* Fix the `explain_mechanic` penetration formula (missing 0% floor) and its Exposure example (-30% by default, not -10% to -25%)

--- Calculators ---
* Count Runic Ward in the EHP raw pool and the low-pool gap check, and pass it through from character data
* Fix penetration discarding negative resistance: spell and DoT DPS clamped `(resistance - exposure) - penetration` at 0%, so Exposure that took an enemy below 0% added no damage. Penetration now floors only itself at 0% and leaves a resistance already at or below 0% unchanged (game definition; ported from PoB `calcPenResist`)
* Fix `dot_calculator` applying Penetration to Ignite and skill damage over time: Penetration only affects Hits (game definition)
* Add a max-hit model to `reconcile_poe_ninja.py` ported from PoB `CalcDefence.lua` (commit 76a451c47): the armour quadratic clamped at the 90% reduction cap, and the Mind Over Matter hit pool. On 80 live 1.0 builds the median gap to PoB's own max hit is under 1% for elemental hits; the old model was 2-3x high with evasion/block folded in

--- Bug Fixes ---
* Fix `import_pob` missing config inputs (quest rewards) stored inside the active `<ConfigSet>` (#230)
* Fix `import_pob` reporting no ascendancy nodes: split them from the main tree using canonical 1.0 node data, read the active tree spec, and count points like PoB (no start nodes or ascendancy choice options) (#230)
* Fix `import_pob` dropping item mod lines without `+` or `%` (flat added damage, per-kill gains); mods are now every line after `Implicits:`, PoB tags stripped (#230)
* Add `source` to `import_pob` skill groups so tree- and item-granted skills are distinguishable (#230)
* Fix `inspect_spell_gem` showing one gem's header over another gem's stats ("Sunder" gave Elemental Sundering's header with Sunder's stats); exact names now win over earlier substring hits, and v2 enrichment is looked up by the resolved gem's effect id (#233)
* Fix `inspect_spell_gem` and `inspect_support_gem` returning a different gem for an exact name ("Parry" gave Arcane Parry, "Cyclone" gave Arctic Cyclone); gems sharing a name list their variant ids, and near matches are labelled with the other candidates (#233)
* Fix `explain_mechanic` answering from unrelated entries that only mention the term ("pin" gave Projectiles, "totem" gave Taunt, "quality" gave Flask, "armour" gave Runic Ward); it now matches entry names and summaries as whole words, accepts common spellings (armour, critical strike, aoe), and lists body-text mentions as pointers (#233)
* Add the in-game keyword definitions (910 terms from `keywordpopups.datc64`) to `explain_mechanic` as Tier 0: GGG's own definition is shown before the hand-authored summary, and game terms with no summary (totem, quality, pinned) get their definition instead of a stat_id list. New extractor `scripts/extract_keyword_popups_v1.py` writes `data/game/keywords/keywords.json`

## Unreleased - poe.ninja character and builds lookups removed

poe.ninja moved its character model (`/api/protected/characters/...`) and builds search (`/api/protected/poe2/builds/.../search`) behind Cloudflare protection that blocks automated clients, and its API docs list both as internal, not for third-party use. The MCP no longer calls them.

### Changed
- `analyze_character`, `import_poe_ninja_url`, `get_pob_code` and `compare_to_top_players` now return a "poe.ninja no longer allows this function" notice that points to `import_pob`. No request is sent to the protected endpoints. Tool descriptions start with `DISABLED:`.
- `import_poe_ninja_url` still parses the URL; `compare_to_top_players` still shows poe.ninja's per-class population overview (unprotected `build-index-state`).
- `health_check verbose` reports the lookup as disabled instead of failed.

### Removed
- The character-model fetch, the PoB-export fetch, the ladder search request and the Cloudflare "blocked" status handling (`STATUS_BLOCKED`, `SEARCH_PATHS`, `_character_version`).

### Unchanged
- Economy price data, account character list, SSE version reads, `check_tree_freshness` (snapshot-versions / index-state) and the class overview: these endpoints are not Cloudflare-blocked.

---

## Version 1.1.1 (2026-12-12) - 1.0 class/ascendancy matrix

Runs every class-carrying tool path (passive tree, PoB export, poe.ninja lookup, build compare) across all 37 playable 1.0 identities (27 ascendancies plus 10 unascended classes) and fixes what failed.

--- MCP Tools ---
* Fix `export_pob` producing codes PoB 1.0 cannot load: the tool ran a stub that wrote a `PathOfBuilding` root with no Spec, losing class and ascendancy for every class; it now uses `PoBXMLGenerator` (PathOfBuilding2, 1.0 class/ascendancy ids)
* Fix `export_pob` silently exporting a Warrior for unknown classes or poe.ninja's "class = ascendancy name" shape; unknown classes and class/ascendancy mismatches now return a clear error
* Fix `inspect_passive_node` not finding Abyssal Lich nodes, ascendancy choice options or cut content; it falls back to ascendancy data and shows what the node replaces
* Fix `inspect_passive_node` returning "Node Not Found" for numeric ids sent as strings

--- Database ---
* Fix Abyssal Lich listing 4 of its 13 nodes; overrides now come from `ascendancypassiveskilloverrides.datc64`, and each node records the Lich node it `replaces`
* Fix Blood Mage listing the cut "DNT Risen Flesh" notable and the dead-end small leading to it; both move to off-graph with `cut_content`

--- Bug Fixes ---
* Fix PoB import reporting an ascendancy of "None" for unascended characters, which sent "None" as the ladder class filter in `compare_to_top_players`

--- Infrastructure ---
* Add `test_class_ascendancy_matrix_1_0.py`: 227 tests across 37 class/ascendancy rows and 4 tool paths, with expected ids taken from game data

## Version 1.1.0 (2026-12-12) - PoE2 1.0 Full Release data

Re-extracts every game dataset from the patched 1.0 install (1,105 balance tables, 849 stat-description files, passive graph) and updates specs, resolvers and runtime code for the 1.0 schema.

--- BREAKING CHANGES ---
* Update `compare_to_top_players` default league to "Conquerors of Wraeclast" (`conquerorsofwraeclast` + hc/ssf/hcssf); character tools default to Standard and resolve the real league from the account; retired Abyss / Runes of Aldur defaults removed
* Rename 54 gems per 1.0 (e.g. Projectile Deceleration -> Heavy Projectiles I, Concentrated Effect -> Concentrated Area, Increased Area of Effect -> Magnified Area I/II); old names still resolve in incompatibility rules

--- MCP Tools ---
* Fix `list_all_base_items` / `inspect_base_item` never reaching extracted base items (fell back to a Nov-2025 DB); `filter_type` now matches item class exactly
* Fix `inspect_support_gem` showing attribute weighting as flat requirements
* Fix support gems reporting a phantom 10 mana cost on spirit gems
* Update support lookup to be accent-insensitive
* Update `search_items` to search canonical base-item, unique and mod JSON (`src/data/item_search.py`); removes the stale `poe2_datc64.db` dependency
* Update `inspect_unique` / `list_uniques` to show game-rendered mod text, flavour text, origin and mod-membership source
* Update `check_tree_freshness` to read the 1.0 `snapshot-versions` endpoint (`PassiveTree-1.0`)
* Update `compare_to_top_players`, `analyze_character`, `import_poe_ninja_url` and `get_pob_code` to report the poe.ninja Cloudflare block with an `import_pob` workaround and a league class overview

--- Calculators ---
* Update ailment constants from 1.0 `gameconstants.datc64`: poison 4s, ignite 5s, bleed 30%/s for 8s (60%/s moving)

--- Database ---
* Update `mods` to 18,697 records; 1.0 inserted a 16-byte column at offset 238; Stat5/Stat6 now extracted
* Update `stats` to 30,149 records; 1.0 renumbered stat rows
* Update `passive_tree` to 10,948 rows with real node ids, ascendancy keys and stat text rendered from game `.csd` files
* Update `ascendancies` to 27 active, adding Duelist (Master at Arms, Knight) and Shadow (Assassin, Infiltrator); ascendancy nodes now datc64-sourced
* Update `support_gems` to 706 records sourced from datc64 with stat effects
* Update `skill_gems` to 1,244 gems; level requirement, cost and spirit overlaid from datc64 (100% reconciled against PoB 1.0)
* Update `stat_descriptions` to 18,472 entries across 27 families, plus 826 per-skill files
* Add `base_items` dataset (5,855 player-visible bases; Shield split into TowerShield/Targe/CrestShield)
* Add `uniques` dataset (514 uniques; 430 with mod text and roll values rendered from 1.0 game files; unique-to-mod membership from PoB Export, labelled per record since the client does not ship it; 84 without mods yet)
* Fix `stat_descriptions` dropping multi-stat descriptions; one shared `.csd` grammar (`csd_parser.py`) recovers 977 root and 1,169 per-skill records
* Fix `spawn_tags.json` reading a stale tag table and listing zero-weight tags
* Update `schema_fingerprints.json` baseline to 1,105 tables

--- API ---
* Add 1.0 league mappings from poe.ninja index-state
* Update poe.ninja client for 1.0 endpoints: `snapshot-versions`, `build-index-state`, `/api/events` SSE and `/api/protected/` paths with legacy fallback; a 403 is reported, not bypassed

--- Infrastructure ---
* Add `passiveskills_spec.py`, `skill_gems_spec.py` and `csd_renderer.py`; update `mods_spec`, `granted_effects_spec` and `characters_spec` for 1.0 layouts
* Add `extract_passive_tree_v2.py`, `extract_gems_datc64_v3.py` and `extract_base_items_v1.py`; un-ignore the full extraction pipeline so 1.0 data can be reproduced
* Add `build_web_passive_tree_v1.py`; the web Timeless Jewel calculator now runs on the 1.0 tree (4,935 nodes, 60 jewel sockets)
* Fix timeless jewel leader mapping (Amanamu, Kulemak, Kurgal, Tecrod, Ulaman) in `timeless_seed_mapper.py` and `seedMapper.js`
* Fix PoB XML export emitting `0_3` versions and PoE1 class ids; now emits `targetVersion="0_1"` / `treeVersion="1_0"` with 1.0 class and ascendancy ids

## Version 1.0.4 (2026-06-16) - permissioned self-update

Closes the "no data release published" gap and adds a consent-based self-update path so the server updates its game data and code only with the user's permission.

--- MCP Tools ---
* Add `check_for_updates` (#191). Reports game-data and code freshness across both layers and, with `apply=true` (explicit consent), applies pending updates. Packaged/.mcpb installs get reinstall guidance; git installs fast-forward `main`

--- Infrastructure ---
* Add a three-mode consent model to data distribution (#191). `ensure_data_current` now gates *upgrades* behind consent (`POE2_MCP_AUTO_UPDATE=1` or `apply=true`); a fresh-install *bootstrap* (no local data) still proceeds automatically since the server can't run without data
* Add `src/data/update_manager.py` (#191). Unifies data + code update detection, install-kind detection (git vs packaged), and consent-gated application
* Fix Windows fd-leak crash in `publish_data_release.py` (#191). `mkstemp`'s file handle was left open, so the post-upload `unlink` failed with WinError 32 *after* the release succeeded
* Un-ignore `src/data/update_manager.py` from the root-scratch `update_*.py` gitignore glob (#191)

--- Data ---
* Publish the `data-v0.5.0-1` game-data release (#191). First `poe2-data.zip` bundle (12 canonical files); activates `data_distributor` and the `.mcpb` CI auto-build

## Version 1.0.3 (2026-05-31) - skill_gems shipped + zero-coverage gap sweep

Follow-up to 1.0.2 the same day. Closes the last 0.5-pending dataset (`skill_gems`), adds the operator/AI-facing docs that were missing across the repo, and lands ~200 new tests filling zero-coverage gaps on load-bearing pure-function modules.

--- Game Data ---
* Ship `data/game/skill_gems/skill_gems.json` (#91). 872 gems extracted from PathOfBuilding-PoE2 `origin/dev @ 9c2bf0316` (patch-day 2026-05-30 commit). 100% gem→effect join rate via `grantedEffectId`. Schema v1: gem metadata (tier, tags, requirements, naturalMaxLevel) + granted_effect (levels with cost/crit_chance/level_requirement, stat_sets with base_effectiveness). 1.6 MB output. `version.json` bumped to `data-v0.5.0-r7`; `datasets_pending_0_5_reextract` is now empty. v1 deliberately defers full Lua `statMap` / `baseFlags` / `constantStats` / `stats` extraction (needs structural Lua parser; tracked for v2)
* Refresh `data/game/README.md` for the 0.5-r5 dataset state (#82). Removed stale "pending re-extract" markers on ascendancies/support_gems/stats; per-dataset table replaces the prose status block

--- Documentation ---
* Add `docs/AI_ASSISTANT_GUIDE.md` (#81). Onboarding doc for AI clients (Claude/ChatGPT/Cursor/Windsurf etc.) — tool surface, parameter alias quirks, game-data sources, known failure modes (incl. CRITICAL #4), common LLM mistakes, workflow patterns
* Add `docs/EXTRACTION_PIPELINE.md` (#84). End-to-end data/game/ regeneration walkthrough — LibBundle3 + pythonnet setup, the 0.5-era gotchas (CoreCLR runtime, parsePaths=False workaround, balance/ subdir, mods row size growth 661→677, ascendancy offset 44), lifecycle checklist for new patches
* Add `docs/SKILL_GEMS_PORT_AUDIT.md` (#85). Scout for the (then-)pending extractor port — PoB2 source shape, existing extractor gaps, recommended schema, open questions. Set up the work that #91 then delivered
* Add `web/README.md` (#86). First README for the standalone Svelte 5 + Vite Timeless Jewel Seed Calculator subproject — tech stack, dev/build/deploy commands, GitHub Pages auto-deploy workflow walkthrough

--- Testing ---
* Add `tests/test_game_data.py` (#83). 19 tests covering the `src/data/game_data.py` base API (path constants, get_version, load_*() helpers, load_metadata, describe). Notable: `test_load_stats_record_count_matches_version_manifest` catches drift between `stats.json` and `version.json` on re-extract
* Add `tests/test_mods_spec.py` (#87). 48 tests for `src/parsers/specifications/mods_spec.py` (central binary parser used by every mod tool). Locks in PR #68's 0.5 row-size relaxation as an explicit regression guard
* Add `tests/test_characters_spec.py` (#88). 27 tests for `src/parsers/specifications/characters_spec.py` (poe.ninja class → PSG starting-node resolution). Cross-consistency tests catch silent drift between `POE_NINJA_CLASS_TO_STARTING_NODE` and `PSG_STARTING_NODES`. Locks in the "poe.ninja calls Druid 'Sorceress'" quirk
* Add `tests/test_defense_calculator.py` (#89). 37 tests for `src/calculator/defense_calculator.py`. Regression guards on the PoE2-vs-PoE1 constants (block cap 50% not 75%, ES recharge 12.5%/s not 20%, ES delay 4s not 2s)
* Add `tests/test_game_data_helpers.py` (#90). 26 tests for the convenience helpers added by PR #80 (find_ascendancies_by_base_class, find_mods_by_stat_id, get_keystones, etc.). Direct continuation of scope deferred from #83
* Add `tests/test_spell_dps_calculator.py` (#92). 41 tests for `src/calculator/spell_dps_calculator.py` (last unmonitored calculator). Anchored to docstring examples; locks in `more` multipliers stacking multiplicatively (not additively — common subtle-correctness trap)

--- Known Issues (carried over from 1.0.2) ---
* CRITICAL #4: poe.ninja builds-list / ladder SPA migration broke `compare_to_top_players` and HTML-scrape fallback (#61). Underlying fix needs the new poe.ninja endpoint reverse-engineered

---

## Version 1.0.2 (2026-05-31) - Patch 0.5 game data + MCP usability sweep

Follow-up to 1.0.1. Where 1.0.1 was non-extraction code compat for the 0.5 patch, 1.0.2 ships the actual extracted 0.5 game data + MCP-handler improvements + accuracy work surfaced during a fresh end-to-end MCP evaluation.

--- Game Data (canonical layout) ---
* Establish `data/game/{dataset}/` repo-as-source-of-truth layout (#69). 5 datasets shipped: mods (16,788 records), passive_tree (9,605 nodes, 82 keystones, 2,151 notables), support_gems (680), ascendancies (37 — including NEW 0.5 Spirit Walker + Martial Artist), stats (26,943 stat IDs). Closes #53 (pip install empty database).
* Inline-resolve `stat_id` strings on every non-empty mod stat entry (#75). 24,632 entries enriched. Consumers no longer need to load `stats.json` separately to resolve `stat_key` references.
* Fix ascendancy `display_name` field — use canonical offset 44 instead of longest-string heuristic (#71). 23 active ascendancies all correctly named.

--- MCP Tools ---
* Add `check_tree_freshness` self-diagnostic tool (#76). Compares local `data/game/version.json` patch_version against poe.ninja's current `PassiveTree` tag from index-state. Reports current / behind / ahead / unable. Pure change-detection per data policy. Tool count: 39 → 40.
* Rewrite `search_mods_by_stat` (#73). Was returning 0 results for "life regeneration" despite 16,788 mods in DB. Now tokenizes the query and searches mod_id + display_name + resolved stat_id strings. Verified: "life regeneration" goes from 0 hits to 173 hits (117 mod_id + 56 stat cross-reference).
* Accept alias parameter names on `inspect_keystone` (`name`), `inspect_spell_gem` (`name`, `gem_name`), `validate_support_combination` (`support_gem_names`, `names`) via `oneOf` in inputSchema (#73). AI-friendliness fix from the May eval.
* SPA-aware character-fetch error templates on `analyze_character` and `compare_to_top_players` (#74). Surfaces the CRITICAL #4 (#61) poe.ninja SPA migration cause up front instead of sending users on a wild-goose chase through profile-privacy and account-format settings. Closes #55 (@dsakura).

--- API ---
* Auto-discover league slug from index-state when `LEAGUE_MAPPINGS` is stale (#62, in 1.0.1 retro). Future leagues work as soon as poe.ninja indexes them, without needing a static map update.

--- Knowledge ---
* Add `Runic Ward` `explain_mechanic` entry (#64, in 1.0.1 retro). PRELIMINARY — numeric mechanics not bundled (waiting on .datc64 mechanics extraction). Documents what we know, what's pending.

--- Documentation ---
* Split Claude Desktop config in README into pip-install (`"command": "poe2-mcp"`) vs source-install (`launch.py`) sub-options (#72). Closes #52.

--- Known Issues (carried over from 1.0.1) ---
* CRITICAL #4: poe.ninja builds-list / ladder SPA migration broke `compare_to_top_players` and HTML-scrape fallback (#61). Per-character JSON API still works for characters in the snapshot; #74 + #65 surface the cause to users instead of silent fail. Underlying fix needs the new poe.ninja endpoint reverse-engineered.
* `skill_gems` dataset not yet in `data/game/` — blocked on PoB2 community shipping 0.5 `tree.json` upstream (verified daily; still not landed as of 2026-05-31). Current pre-0.5 skill data in `data/pob_active_skills.json`.

---

## Version 1.0.1 (2026-05-30) - Patch 0.5 "Return of the Ancients" Compatibility

Compatibility updates for PoE2 Patch 0.5 (released 2026-05-29). Code-level fixes that work without re-extracted game data. Local passive tree and item mod data remain stale pending `.datc64` re-extraction; see Known Issues below.

--- API ---
* Add Runes of Aldur league (+ HC/SSF/HCSSF variants) to `LEAGUE_MAPPINGS` (#59). Slugs confirmed via `/poe2/api/data/index-state`: `runesofaldur`, `runesofaldurhc`, `runesofaldurssf`, `runesofaldurhcssf`
* Update default league from stale "Abyss" to "Runes of Aldur" on `get_character` and `_scrape_character_page` (#59)
* Auto-discover league slug from index-state when `LEAGUE_MAPPINGS` is stale, so future leagues work before the static map is updated (#62)

--- Calculators ---
* Stub `runic_ward` field on `DefensiveStats` for PoE2 0.5 Verisium Runeforging defense layer (#59). Not yet layered into mitigation; requires local extraction

--- Knowledge ---
* Add `Martial Artist` (Monk) and `Spirit Walker` (Huntress) to `ASCENDANCY_TO_CLASS` (#59). Class mapping only; node data pending re-extraction
* Commit `src/parsers/ascendancy_resolver.py` as a tracked module (#59). Was previously imported by `mcp_server.py` but untracked, so fresh checkouts would fail to import

--- Bug Fixes ---
* Fix pip console entry-point `poe2-mcp` invoking async `main()` without `asyncio.run()` (#60). Closes #56 (@MagicJoseph)

--- Documentation ---
* Correct README tool count from 32 to 39 and document the live Path of Building bridge (`pob_*` tools) (#58)

--- Infrastructure ---
* Bump vite 7.3.1 to 7.3.3 in /web (#50, dependabot)
* Bump postcss 8.5.6 to 8.5.14 in /web (#51, dependabot)

--- Known Issues (extraction-dependent, not in this release) ---
* CRITICAL: poe.ninja builds-list / ladder SPA migration broke `compare_to_top_players` and the HTML-scrape fallback (#61). Per-character JSON API still works but returns 404 for characters not present in the snapshot version (excludes freshly-rolled characters)
* Local passive tree pre-0.5: 16.21% miss rate measured vs poe.ninja's `PassiveTree-0.5` asset (4,480 nodes; local 4,094). Pending `.datc64` re-extraction
* Ascendancy node data stale for 6 reworked ascendancies + 2 new ones; mapping in place, node data pending re-extraction
* Item mod DB missing Runic Ward / Runeforging mods; pending re-extraction
* `runic_ward` field exists on `DefensiveStats` but is not layered into `calculate_ehp`; pending mechanics extraction

---

## Version 1.0.0 (2025-12-16) - First Major Release

The first stable release of the PoE2 Build Optimizer MCP server. Provides 32 MCP tools for AI-powered character analysis and build optimization.

--- Core Features ---
* 32 registered MCP tools for character analysis, validation, and optimization
* Multi-source character fetching (poe.ninja, official API, HTML scrape fallback)
* Path of Building import/export support
* Comprehensive game mechanics knowledge base

--- MCP Tools ---
* Character analysis: `analyze_character`, `compare_to_top_players`, `import_poe_ninja_url`
* Validation tools: `validate_support_combination`, `validate_build_constraints`
* Gem inspection: `inspect_support_gem`, `inspect_spell_gem`, `list_all_supports`, `list_all_spells`
* Passive tree: `list_all_keystones`, `inspect_keystone`, `list_all_notables`, `inspect_passive_node`
* Base items: `list_all_base_items`, `inspect_base_item`
* Item mods: `inspect_mod`, `list_all_mods`, `search_mods_by_stat`, `get_mod_tiers`, `validate_item_mods`
* Path of Building: `import_pob`, `export_pob`, `get_pob_code`
* Knowledge: `explain_mechanic`, `get_formula`

--- Token Optimization ---
* Pagination support with `limit` (default 20) and `offset` parameters
* Detail level filtering (`summary`, `standard`, `full`) for response verbosity control
* Compact output format with abbreviated JSON keys for programmatic consumption

--- Data Sources ---
* 4,975+ passive tree nodes with full stat text
* 335+ ascendancy nodes (99% coverage)
* 14,269 item modifiers (prefixes, suffixes, implicits)
* Complete skill gem data from Path of Building
* Support gem effects and interaction data

--- Infrastructure ---
* SQLite database with async support (aiosqlite)
* Multi-tier caching (memory -> Redis optional -> SQLite)
* Rate limiting with exponential backoff
* Comprehensive test suite

---

## Prior Development History

See git commits before 2025-12-16 for development history leading to v1.0.0.
