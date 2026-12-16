--- Database ---
* Fix `FreshDataProvider` serving pre-1.0 active skills: load them from `data/game/skill_gems/skill_gems.json` (1.0) over the 0.x `complete_models/active_skills.json`
* Remove the 0.3-era `data/poe2_spell_gems_database.json` and `data/poe2_support_gems_database.json` from git and from the data release bundle

--- Calculators ---
* Fix `GemSynergyCalculator` reading the gitignored pre-1.0 `pob_complete_skills.json`: constantStats and effectiveness now come from `data/game/skill_gems/skill_gems_v2.json`
* Fix `GemSynergyCalculator` falling back to the 0.3 gem databases; spell base damage, crit, cost and cast time now come from 1.0 game data
* Fix `SkillOptimizer` recommending supports from the 0.3 scraped support database; it now uses 1.0 `support_gems.json` names and skill-type rules
