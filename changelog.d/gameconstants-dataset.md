--- Database ---
* Add `data/game/gameconstants/gameconstants.json`: all 257 rows of 1.0 `gameconstants.datc64` (Id, Value, Divisor, scaled value) as a git-tracked dataset
* Add `scripts/extract_gameconstants_v1.py`, which validates the 16-byte row layout and known anchors (poison 4s, ignite 5s, bleed 8s, deflection 40) and refuses to write on a layout change
* Add `src/data/game_constants.py` loader with `get_constant` and `get_scaled_constant`
