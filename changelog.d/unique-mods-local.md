--- Database ---
* Add mod lists for 11 uniques that PoB Export has no mod ids for (Kaom's Roots, Agnar, Prism of Belief, The Flame of Hope, Winter's Bite...), taken from the game's own `Unique*` mod rows and labelled `mod_membership_source: "game_unique_mod_rows"`
* Add the matching rule: a row joins a unique only if it is the single row in the 1.0 mods table that explains a line seen on every live copy of that unique, or if its id spells the unique's full name; random-pool families (Domhan, Loreweave, Heart, MutatedVaal, Passage) are never assigned
* Add `mod_membership_complete: false`, per-row evidence and the live lines no single row explains to these records, plus a `game_unique_mod_rows` summary (filled, held-back rows, unresolved lines) in `_meta`

--- MCP Tools ---
* Update `inspect_unique` to label game-row mod lists as partial and list the live lines not pinned to a mod row
