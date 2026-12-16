--- Infrastructure ---
* Remove the poe2db.tw scrapers (`scripts/scrape_poe2db_supports.py`, `scripts/populate_database.py`, `src/utils/scraper.py`): the project uses only local game data, and nothing at runtime read what they wrote

--- MCP Tools ---
* Update `health_check` to stop warning that an empty items table needs `populate_database.py`; item data comes from the 1.0 `data/game/` JSON
