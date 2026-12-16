--- Infrastructure ---
* Add headless Path of Building mode (`python -m src.pob.headless --port N`, `PoBClient.start_headless`): runs PoB's calc code and the MCP bridge with no window from a private copy of the installed PoB's Lua tree, so the bridge keeps answering while another app such as the game has focus
