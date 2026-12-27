# AI Assistant Guide

For the AI that calls the tools, not for the player. The tool schemas are the source of truth for names and options; this page covers what they don't say.

## The idea

The server returns facts from the PoE2 1.0 game files and from Path of Building. You do the reasoning. If a tool says something is unknown or not checked, tell the player that instead of filling the gap.

## Start with the build

poe.ninja no longer allows character lookups. `analyze_character`, `import_poe_ninja_url`, `get_pob_code` and `compare_to_top_players` only return a notice, so don't start with them and don't troubleshoot the player's privacy settings.

1. Ask for a Path of Building code or file. On poe.ninja, the player can copy one from the character's page in the browser.
2. `import_pob` reads it and returns a **build id**.
3. Pass `build_id` to the other tools instead of repeating the build: `validate_build_constraints`, `reconcile_defensive_stats`, `analyze_passive_tree`, `export_pob`, `pob_load_build`, `pob_attribute_damage`.

Ids are lost when the server restarts. Then read the build again.

## Which tool for which question

| Question | Tool |
|---|---|
| Is this build missing something? | `import_pob`, then `validate_build_constraints` |
| What adds the most damage? | `pob_attribute_damage` (needs Path of Building open) |
| Which supports for this skill? | `pob_find_best_supports` for the open build, `find_best_supports` without one |
| Which item is an upgrade? | `pob_find_gear_upgrade`, then `search_trade_items` for the price |
| Do these supports work together? | `validate_support_combination` |
| Where do I get this stat? | `find_stat_sources` |
| What can roll on this item? | `get_available_mods` with `item_class`; tiers: `get_mod_tiers` |
| Can this item exist? | `validate_item_mods` |
| How does this mechanic work? | `explain_mechanic` |
| Is the data current? | `check_for_updates`, `check_tree_freshness` |

For the live `pob_*` tools, run `pob_status` first. Prefer their numbers to the offline ones: Path of Building sees the whole build.

## Names

- 1.0 renamed many gems, and older guides (and your training data) use the old names. The tools name the new one: "'Concentrated Effect' is now called Concentrated Area."
- Tiers are part of a gem's name: `Rapid Attacks I`, `Rapid Attacks II`. Two tiers of one gem can't be used together.
- A misspelled name is never replaced silently. Read the "Did you mean" line and call again.
- Options you misspell are reported as "not used" at the top of the reply.

## Reading replies

- Long lists come in pages. Use the `offset` that the reply gives you.
- `explain_mechanic` shows the game's own definition first. The "hand-authored summary" below it is this project's explanation; if they disagree, the game's text is right.
- `get_formula` labels each formula that comes from Path of Building with "per PoB".
- `search_trade_items` needs no login. The trade site limits searches; when the limit is reached, the reply says how long to wait.

## Data policy

Game data comes from the game files. Don't fill gaps from wikis or other sites: PoE2 changes every patch and they are often out of date.

If a result looks wrong, check `check_for_updates`, then offer the player `report_error`. It saves a report without build data and sends nothing.
