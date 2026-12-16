--- MCP Tools ---
* Add three modes to `pob_find_gear_upgrade`:
  - `jewel_ceiling` - re-rolls every rare jewel in the passive tree to 2 prefixes + 2 suffixes from PoB's ModJewel.lua, one at a time, keeping a new jewel only if it beats the old one
  - `runes` - best rune, soul core or idol per socket of the slot's item from ModRunes.lua; runes that change what the item may hold (extra crafted modifier, affix allowance) are locked, and "Limited to" runes are counted over every equipped item
  - `corruption` - every corruption implicit the slot's uncorrupted base can roll from ModCorrupted.lua, added as one more implicit
* Measure every candidate's validity against the build as it was before the search, so the EHP floor cannot drift while the jewel and rune modes change the build step by step
* Leave an affix slot open in the greedy rare and jewel fill when every remaining affix would break the validity rules
