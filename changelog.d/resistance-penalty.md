--- MCP Tools ---
* Add the area-level elemental resistance penalty to `get_live_game_state` and state the endgame penalty assumption in `validate_build_constraints`

--- Knowledge ---
* Fix the resistance penalty in `explain_mechanic` and `get_formula`: it grows with area level to -60% from area level 65 (maps), not -30% after Act 5

--- Infrastructure ---
* Add `scripts/extract_resistance_penalty_v1.py` and `data/game/resistance_penalty/resistance_penalty.json` from `resistancepenaltyperarealevel.datc64`
