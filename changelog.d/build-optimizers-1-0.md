--- MCP Tools ---
* Add `find_best_supports`: beam-search the five 1.0 support gems that give one skill the most single-target hit DPS (more/less, increased, gain-as, conversion, crit, speed); lineage, spirit, cooldown and life-cost supports are left out. Replaces the old placeholder `GemSynergyCalculator` handler
* Add `rank_damage_builds`: rank level 80 builds across spells and attacks; per skill it picks supports, crafts the best weapon from 1.0 bases and mods (3 prefixes + 3 suffixes, item level 82, 20% quality, at most one "+level of skills" affix) and spends 8 ascendancy points on each ascendancy's best nodes, returning a DPS breakdown and the model's assumptions

--- Calculators ---
* Add 1.0 hit damage model (`v2_damage_model.py`), stat translation from skill and support stat ids (`v2_stat_translate.py`) and spell/attack skill lookup with weapon damage, attack multipliers and skill conversion (`v2_skill_db.py`)
* Add `weapon_crafter.py`, `ascendancy_damage.py` (path cost from the passive tree graph), `v2_support_optimizer.py` and `build_ranker.py`
* Note the model is single target only: no damage over time, ailments, extra projectiles, chains or repeats; the rest of the character is a flat +100% increased damage and +50% increased crit chance; item class spawn tags are reconstructed because the data export does not carry them

--- Bug Fixes ---
* Fix `calculate_character_dps` adding increased crit chance as percentage points (13% base + 150% increased read as 100%); it now multiplies the skill's base crit chance (13% x 2.5 = 32.5%)
* Fix `calculate_character_dps` answering Fireball, Spark and Arc from hand-entered placeholder stats; spells are now looked up in `skill_gems_v2.json` (1.0 per-level data) first, with `SPELL_DATABASE` as a fallback only
