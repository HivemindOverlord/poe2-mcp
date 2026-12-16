--- Database ---
* Fix passive tree stat lines split mid-sentence: when GGG hard-wraps one long sentence with a line break ("... if you've" / "used a Mana Flask in the past 8 seconds"), `tree.json`, `nodes.json`, `psg_passive_nodes.json` and the web calculator's `passive_tree.json` now carry it as one line. Separate statements (keystones such as Oasis) and ":" lists stay one per line. 61 nodes fixed, 28 of them in PoB's tree
* Fix passive stats rendered with the character-panel `table_only` phrasing ("More damage per leap@20%"): the tooltip wording wins ("Stags deal 20% more damage per leap"; The Catha's Guidance and two atlas nodes)

--- Infrastructure ---
* Add `--extracted` to `build_web_passive_tree_v1.py`
