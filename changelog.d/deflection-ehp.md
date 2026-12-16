--- Calculators ---
* Add Deflection to `DefenseCalculator`: deflect chance from Deflection Rating vs attacker accuracy (per PoB, 95% cap), Lucky deflect, and 40% damage prevented on deflected hits (`keywordpopups.datc64`, `gameconstants.datc64`)
* Add Deflection as a mitigation layer in `EHPCalculator` EHP, defense-gap layer count and `calculate_defense_value("deflection_rating")`
* Fix `calculate_defense_value` dropping Runic Ward and other fields from the upgraded stats
* Update EHP character paths in `mcp_server` to pass Deflection Rating through when character data has it
