# MCP Bridge Addon for Path of Building (PoE2)

This addon enables bidirectional communication between [poe2-mcp](https://github.com/HivemindOverlord/poe2-mcp) and Path of Building, allowing AI-powered build analysis with visual feedback.

## Features

- **Push builds to PoB**: Send character data from poe.ninja directly to PoB for visualization
- **Pull calculations**: Read DPS, EHP, resistances, and other stats from PoB's calculation engine
- **Real-time feedback**: See the impact of suggested changes instantly in PoB
- **Skill management**: Add, modify, or replace skill setups via MCP commands
- **Passive tree access**: Query allocated nodes and modify the tree programmatically

## Installation

### Quick Install

poe2-mcp installs the addon for you:

1. Ask your MCP client to run `pob_install_addon`. It finds your PoB (PoE2) install automatically; pass `pob_path` if PoB lives somewhere unusual.
2. Restart Path of Building.
3. Run `pob_status` to confirm the addon is deployed, `Launch.lua` is patched and the bridge is reachable.

### What Gets Modified

`pob_install_addon` makes minimal changes to your PoB installation. In the packaged Windows release, PoB's files sit directly in the install folder, so read `src/` below as that folder.

1. **Adds** the `Addons/MCPBridge/` folder to `src/`
2. **Adds ONE line** to `src/Launch.lua` to load the addon
3. **Saves** the unpatched `src/Launch.lua` as `src/Launch.lua.mcp_backup`, refreshed each time the line is added (first install, or re-patch after a PoB update)

See `src/WHAT_THIS_DOES.txt` for complete details on what the installer does.

### Manual Installation

If you prefer to install by hand:

1. Copy the `pob_addon/src/Addons` folder to `<PoB Install>/src/`
2. Add this line to `src/Launch.lua` after line ~79:
   ```lua
   pcall(dofile, GetScriptPath()..'/Addons/init.lua') -- MCP Bridge Addon Loader
   ```

## Usage

### With poe2-mcp

Once installed, the addon starts automatically when you launch Path of Building. Use the MCP tools to connect:

```
# In Claude/poe2-mcp
> Is Path of Building connected?
[Uses pob_status]

> Load this build into PoB
[Uses pob_load_build with a share code or XML]

> What's my DPS according to PoB?
[Uses pob_get_calcs]
```

The MCP tools are `pob_status`, `pob_install_addon`, `pob_get_build`, `pob_get_passive_tree`, `pob_load_build`, `pob_get_calcs`, `pob_attribute_damage` (per-part DPS/EHP value, measured by removing each part and reloading) and `pob_find_gear_upgrade` (best item for one gear slot: every fitting unique, a best-case rare on the slot's base, a re-roll of the slot's rare that keeps its fractured/desecrated/crafted lines, the best rune per socket (runes that change the item's crafted-mod or affix allowance are locked), the best corruption implicit for an uncorrupted item (for runes and corruption, slot `all` searches every gear slot holding an item, skips empty, already-corrupted or socketless items with the reason, then measures every subset of the improving slots together, at most the top 6 by gain, and reloads the best valid one to confirm), or, with no slot, every rare jewel in the passive tree re-rolled to 2 prefixes + 2 suffixes; each candidate is swapped in, reloaded and must keep EHP >= 90%, attributes and skill-cost sustain, always measured against the build as it was before the search; item data is read from your PoB install's `Data/` folder) and `pob_find_best_supports` (best support set for the main skill on the finished build: every support whose game skill types fit is screened added to the current set, the strongest are searched by coordinate descent over the support slots from the current set and from empty, swapped in place without reloads, and the winner is reloaded to confirm; skill-granting supports stay in place; same rules). The commands below are the addon's full JSON-RPC surface, which those tools call.

### Available Commands

The bridge accepts JSON-RPC commands on port `49085`.

**System / build**
| Command | Description |
|---------|-------------|
| `ping` / `status` | Health check / server status |
| `get_build` | Current build as XML or PoB code |
| `load_build` / `load_build_direct` / `new_build` | Load a build (mode-switch / in-place / empty) |
| `recalculate` | Force a calc refresh (use sparingly — heavy) |

**Calculation output**
| Command | Description |
|---------|-------------|
| `get_calcs` | Key stats (DPS, life, ES, resists, attributes) |
| `get_output` | Only the requested output fields (avoids huge dumps). In this and `get_calcs`, damage stats are those of one minion when the main skill summons it (1.4.0); `UsedByTotem` marks the damage of one totem (1.5.0) |
| `get_full_dps` | Full DPS incl. triggered/DoT skills, per-skill list |
| `get_defense_stats` / `get_skill_dps` / `get_raw_output` | Focused defense / per-group DPS / raw output |
| `get_stat_breakdown` | **Modifier-by-modifier "why" for a stat** (defensive/attribute/resist) |
| `compare_with_snapshot` | Diff current calcs vs a saved snapshot |

**Skills**
| Command | Description |
|---------|-------------|
| `get_skills` / `get_skill_parts` | List socket groups / a group's active skills + parts (`group_index` is PoB's live index; omit it for the main group) |
| `get_main_skill` | PoB's calculated main skill: live socket-group index, skill name, part, and whether PoB shows an average hit instead of DPS (1.2.0) |
| `set_skill_group` | Add/replace a socket group (paste format) |
| `set_group_gems` | Replace a group's gems **in place**; gems already in the group keep their stat set, skill part and corruption (`keep_state: false` resets them) (1.3.0) |
| `set_group_supports` | Replace only a group's **supports**, keeping its active and item-granted skills (e.g. a weapon's Dagger Stab) (1.3.0) |
| `set_main_skill_group` | Set which group is the main skill |
| `set_displayed_skill` | Set the displayed active skill + part (trigger/DoT skills) |

**Passive tree**
| Command | Description |
|---------|-------------|
| `get_passive_tree` | Allocated nodes (class, ascendancy, points) |
| `search_tree_nodes` | Search the full tree by stat keyword(s) |
| `set_passive_node` | Allocate (auto-paths) / deallocate a node |
| `reset_tree` | Reset to class start (for a clean respec) |

**Items / config**
| Command | Description |
|---------|-------------|
| `get_items` | Equipped items + mods |
| `check_item` | Modifier lines of an item text (`raw`) that PoB cannot calculate (1.6.0) |
| `get_config` / `set_config` / `set_config_input` | Read / write config inputs |
| `list_config_options` | Enumerate available config options + values |
| `get_custom_mods` / `set_custom_mods` | Read / write custom modifier text |
| `set_character_level` | Set level (passive-point budget) |

**Character import (Path of Exile API)**
| Command | Description |
|---------|-------------|
| `import_download_list` | Download the account's character list |
| `import_get_state` | Poll import state + character list |
| `import_select_char` | Select a character by name |
| `import_run` | Import `tree` or `items` for the selected character |

> **Tip:** import the **passive tree before items** — importing a tree while a minion-summon is the main skill triggers a PoB crash (see poe2-mcp's bug report to upstream PoB).

### Example JSON-RPC Request

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "get_calcs",
  "params": {}
}
```

### Example Response

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "TotalDPS": 1234567,
    "Life": 4500,
    "EnergyShield": 0,
    "FireResist": 75,
    "ColdResist": 75,
    "LightningResist": 75,
    "ChaosResist": 30
  }
}
```

## Configuration

Edit `src/Addons/MCPBridge/config.lua` to customize:

```lua
MCPConfig.PORT = 49085        -- TCP port (change if conflicts)
MCPConfig.ENABLED = true      -- Master enable/disable
MCPConfig.LOG_COMMANDS = true -- Log commands to console
MCPConfig.AUTO_START = true   -- Start server on PoB launch
```

## Uninstallation

poe2-mcp has no uninstall tool. Remove the addon by hand:

1. Delete `src/Addons/MCPBridge/` folder and `src/Addons/init.lua`
2. Remove the `pcall(dofile...)` line from `src/Launch.lua`
3. Delete `src/Launch.lua.mcp_backup`

Removing only the loader line leaves the rest of `Launch.lua` as it is, so this is safe after a PoB update. `src/Launch.lua.mcp_backup` is for recovery by hand if PoB will not start after installing.

## Security

- **Localhost only**: The server binds to `127.0.0.1` and cannot accept remote connections
- **No external network**: The addon does not make any internet connections
- **Read before install**: All source code is included; review `WHAT_THIS_DOES.txt`
- **Non-destructive**: Your builds are never modified without explicit commands
- **Easy removal**: Deleting the addon files and the one added line restores the original state

## Known Limitations

These apply to every install method (pip, source, `.mcpb`, Docker). Both were found in end-to-end testing for #229.

### PoB only answers while it is running frames

The bridge answers requests from inside PoB's `OnFrame` hook, and PoB only runs a frame when its render window receives window messages. An idle, backgrounded or minimized PoB accepts the TCP connection (the OS does that) but never reads the request.

On Windows, `PoBClient` handles this itself (`src/pob/frame_pump.py`): while a command is in flight, and for 1.5 s afterwards so PoB can finish the recalculation the command scheduled, it posts `WM_MOUSEMOVE` to PoB's render window every 50 ms. It does not focus the window or move the cursor, and it works while PoB is minimized. PoB opens two windows with the same title (the SimpleGraphic console and the `GLFW30` render window), and only the render window drives frames, so the pump matches on the window class.

The pump is per bridge port. With two PoB instances open (the addon falls back from 49085 to 49086-49088), the MCP tools keep using the one they started with, `pob_status` names the others, and `pob_status` with `port` switches. Each `PoBClient` drives only the PoB that owns its port: the pump finds the PID listening on that port (`GetExtendedTcpTable`) and posts only to that process's window. It falls back to the first PoB window only when the PID can't be found. Before this, the pump drove whichever PoB was on top, and the other instance's calls timed out with sockets left in `CLOSE_WAIT`.

On other platforms, or for clients other than `PoBClient`, keep PoB in the foreground while the `pob_*` tools run.

### Headless mode (no window)

The frame pump cannot wake PoB while another app (a game) has focus: SimpleGraphic stalls completely. Headless mode avoids the GUI entirely. It runs PoB's own Lua calc code in the install's LuaJIT (`lua51.dll`) with no window and loops `OnFrame` every 10 ms, so the bridge always answers. Results match the GUI.

```bash
python -m src.pob.headless --port 49100      # from the repo root; runs until stopped. The MCP tools find it on 49100 when no PoB window answers
```

```python
from src.pob.client import PoBClient
client = PoBClient.start_headless(port=49100)  # returns once the bridge answers ping
client.load_build(xml=build_xml)
client.get_calcs()["CombinedDPS"]
```

- It reads the installed PoB and never modifies it. The first run copies PoB's Lua tree (about 450 MB) to `cache/pob_headless/tree`; later runs reuse it until PoB updates (`manifest.xml` changes). `POE2_MCP_POB_HEADLESS_CACHE` moves it.
- The copy's `config.lua` takes its port from `POB_BRIDGE_PORT`, so several headless copies can run side by side on different ports. The GUI add-on keeps 49085, and headless refuses 49085-49088.
- The packaged PoB install is all headless mode needs. `pob_addon/headless/RuntimeStubs.lua` stands in for the GUI host's global API (drawing, images, modules, console), so no PoB source checkout is required.
- A headless PoB started by `start_headless` stops when the starting Python process exits, or with `stop_headless(port)`. Its log is `cache/pob_headless/headless_<port>.log`.
- No update checks or network access run from the headless copy. Windows only (it uses the packaged PoB's DLLs).

### A PoB update needs one extra restart

A PoB update replaces `src/Launch.lua`, which removes the addon's loader line. The addon files in `src/Addons/MCPBridge/` stay, but PoB no longer loads them, so the bridge is unreachable after the update.

Run `pob_status`. It detects the missing hook, re-applies it and tells you to restart PoB. After that one restart the bridge is back. The re-patch also refreshes `Launch.lua.mcp_backup` from the updated file, so the backup always matches your current PoB version.

## Troubleshooting

### Requests time out but the connection succeeds

PoB is not running frames. With `PoBClient` on Windows this is handled automatically; otherwise bring PoB to the foreground. See [PoB only answers while it is running frames](#pob-only-answers-while-it-is-running-frames).

### Bridge stopped working after a PoB update

See [A PoB update needs one extra restart](#a-pob-update-needs-one-extra-restart).

### PoB won't start after installation

1. Copy `src/Launch.lua.mcp_backup` over `src/Launch.lua` (the backup is the unpatched file from your current PoB version)
2. Check that you have the correct PoB version (PoE2 fork)
3. Report the issue on GitHub with any error messages

### Connection refused

1. Make sure PoB is running
2. Check if another application is using port 49085
3. Try changing the port in `config.lua`

### Commands not working

1. Check PoB's console (F1) for error messages
2. Ensure a build is loaded in PoB
3. Verify JSON-RPC format is correct

## License

AGPL-3.0-or-later, copyright Porter Tech LLC - Same as poe2-mcp. See [LICENSE](../LICENSE).

## Credits

- Path of Building (PoE2 Fork): https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2
- poe2-mcp: https://github.com/HivemindOverlord/poe2-mcp
