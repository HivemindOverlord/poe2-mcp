# Trade Site Login

> **Optional.** `search_trade_items` works without a login. With one, the site allows more filters in a search.

The trade site has no login for other programs, so the server uses the session cookie of your browser login, `POESESSID`.

## Option 1: Let the script fetch it

This needs a source checkout (`git clone`).

```bash
pip install playwright
playwright install chromium
python scripts/setup_trade_auth.py
```

A browser opens. Log in as usual, including two-factor login. The script waits up to 5 minutes, then saves the cookie to `.env` in the project folder. It never sees your password.

## Option 2: Copy it by hand

1. Log in on [pathofexile.com/trade2](https://www.pathofexile.com/trade2) in your browser.
2. Press F12 and open **Application > Cookies > https://www.pathofexile.com** (Firefox: **Storage**).
3. Copy the value of `POESESSID`.
4. Give it to the server:
   - **Source checkout:** add `POESESSID=<value>` to `.env` in the project folder.
   - **pip or Docker:** set it in your AI assistant's config, under `env`:

```json
{
  "mcpServers": {
    "poe2-optimizer": {
      "command": "poe2-mcp",
      "env": { "POESESSID": "your_cookie_value" }
    }
  }
}
```

For Docker, see [Docker settings](../../README.md#settings). Restart your AI assistant afterwards.

## Keep it private

Anyone who has the cookie is logged in to the site as you. Don't share it, and don't post your `.env` or config file. To make it invalid, log out on pathofexile.com.

## Problems

| Problem | Fix |
|---|---|
| "Playwright not installed" or the browser doesn't open | Run the first two commands of option 1 again |
| "Timeout waiting for login" | Run the script again and log in within 5 minutes |
| It worked, and now searches with a login fail | The cookie ends when you log out, clear your cookies or don't use the site for a while. Get a new one |
