--- Calculators ---
* Update the DoT calculator to read ignite, poison and bleed magnitudes and durations, and the shock multiplier, from `gameconstants.datc64`
* Update the spell DPS calculator to read the shock multiplier from `gameconstants.datc64`
* Update the defense calculator to read the deflected-damage share, the ES recharge delay and the minimum hit chance from `gameconstants.datc64`
* Update the stun calculator to read the Light Stun minimum chance from `gameconstants.datc64`; label the 3 s Heavy Stun duration as not in game data
* Add `get_game_constant` to `src/data/game_constants.py`: cached float lookup with a logged fallback

--- Knowledge ---
* Update `explain_mechanic` ailment, stun, energy shield, Runic Ward, Culling Strike, Rage and Fortified text to render its numbers from `gameconstants.datc64`
* Fix energy shield recharge delay text: 2 s to 4 s (`BaseShieldRegenCooldownTimeMs`)
* Fix chill and shock duration notes: 2 s and 4 s were the player values; enemies take 8 s (`BaseChillDuration`, `BaseShockDuration`)
