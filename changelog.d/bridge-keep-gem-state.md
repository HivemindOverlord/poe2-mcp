--- MCP Tools ---
* Fix the PoB bridge's `set_group_gems` dropping each gem's stat set, skill part and corruption on a swap: Essence Drain fell back from its DoT stat set to the hit (634k -> 150k DPS) and corrupted gems lost their extra level
* Add the bridge command `set_group_supports` (addon 1.3.0): replaces only a group's supports, keeping its actives, including item-granted skills such as a weapon's Dagger Stab
