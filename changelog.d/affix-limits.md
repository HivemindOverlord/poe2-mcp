--- MCP Tools ---
* Add `rarity` argument to `validate_item_mods` and `get_available_mods` (default rare)

--- Bug Fixes ---
* Fix prefix/suffix limits ignoring item rarity: magic items now allow 1 prefix and 1 suffix, rare 3 and 3, normal none, read from `rarity.datc64`
