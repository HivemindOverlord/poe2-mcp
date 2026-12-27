# PoE2 MCP Server - Setup Guide

> **Community Project**: This is an independent, fan-made project. Not affiliated with or endorsed by Grinding Gear Games.

## Quick Setup (5 Minutes)

### Step 1: Install the Package

**Option A: PyPI (Recommended)**
```bash
pip install poe2-mcp
```

**Option B: From Source**
```bash
git clone https://github.com/HivemindOverlord/poe2-mcp.git
cd poe2-mcp
pip install -e .
```

**Option C: .mcpb Bundle**
1. Download the `.mcpb` file from the [latest Desktop build](https://github.com/HivemindOverlord/poe2-mcp/releases/tag/mcpb-latest)
2. In Claude Desktop: Settings > Extensions > Install Extension
3. Select the downloaded file

### Step 2: Configure Your AI Assistant

#### Claude Desktop

Edit your config file:
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "poe2-optimizer": {
      "command": "poe2-mcp"
    }
  }
}
```

Or if running from source:
```json
{
  "mcpServers": {
    "poe2-optimizer": {
      "command": "python",
      "args": ["/path/to/poe2-mcp/launch.py"]
    }
  }
}
```

Restart Claude Desktop after saving.

### Step 3: Verify Installation

Ask your AI assistant:
> "Use the health_check tool to verify the PoE2 MCP server is working"

The reply should end with "ALL SYSTEMS OPERATIONAL".

## What's Included

The [README](../../README.md#available-tools) lists every tool with a short description. The game data covers skill and support gems, the passive tree, item mods, base items and uniques of PoE2 1.0.

## Optional Setup

### Path of Building

With Path of Building (PoE2) open, your assistant can measure your build in it. Ask it to run `pob_status`, then `pob_install_addon` if the addon is missing. Restart Path of Building afterwards.

### Trade site login

`search_trade_items` works without a login. With one, the site allows more filters in a search. See [Trade Site Login](TRADE_AUTH_SETUP_GUIDE.md).

### Settings

If you installed with pip, set them in your assistant's config, under `env`:

```json
{
  "mcpServers": {
    "poe2-optimizer": {
      "command": "poe2-mcp",
      "env": { "LOG_LEVEL": "DEBUG" }
    }
  }
}
```

In a source checkout, copy `.env.example` to `.env` in the project folder instead. The file explains each setting; none is required.

## Testing the Setup

Ask your AI:

1. "Run health_check with verbose=true"
2. "Tell me about the Chaos Inoculation keystone"
3. "Can I use Rapid Attacks I and Rapid Attacks II together?" (The answer is no: they are two tiers of one gem.)
4. "Import this PoB code and check my build: eNrtW..."

For the last one, export your character from Path of Building (**Import/Export Build > Generate**), or copy the code from its poe.ninja page in your browser. poe.ninja no longer lets this server look up characters itself.

## Troubleshooting

### "Server not found" in Claude Desktop

1. Verify Python is in your PATH: `python --version`
2. Check config path is absolute, not relative
3. Try running directly: `poe2-mcp` or `python launch.py`
4. Check Claude Desktop logs for errors

### "poe.ninja no longer allows this function"

poe.ninja blocks character lookups by other programs. Copy the Path of Building code from the character's page in your browser and ask your assistant to import it.

### Tools return empty results

Run `health_check`. It lists each data set and what is missing. If data is missing, restart the server with an internet connection: it downloads the game data.

### Windows-Specific Issues

If `poe2-mcp` command not found after pip install:
```bash
# Add Python Scripts to PATH, or run directly:
python -m src.mcp_server
```

### Rate Limiting

If you see rate limit errors:
- The server has built-in rate limiting
- Wait a few minutes and retry
- Reduce request frequency

## Updating

### PyPI Install

```bash
pip install --upgrade poe2-mcp
```

### From Source

```bash
cd poe2-mcp
git pull origin main
pip install -e .
```

## Getting Help

- [GitHub Issues](https://github.com/HivemindOverlord/poe2-mcp/issues)
- [README](../../README.md)
- [Architecture Docs](../ARCHITECTURE.md)

## Requirements

- Python 3.10 or higher
- About 200 MB of disk space for the game data
- Internet connection for game data updates and trade searches
