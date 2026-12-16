--- MCP Tools ---
* Add `pob_find_gear_upgrade`: finds the best item for one gear slot of the build open in Path of Building, in three modes:
  - `unique` - every unique PoB knows for the slot's item class, rolls at max, the slot's runes kept
  - `rare_ceiling` - best-case rare on the slot's base (greedy 3 prefixes + 3 suffixes, best tier <= ilvl 86)
  - `reroll_keep_specials` - re-rolls the plain affixes of the slot's rare, keeps fractured/desecrated/crafted lines
* Reject candidates that drop EHP below 90% of the current build, add an attribute shortfall, or can no longer sustain skill costs
