# Trade Search Guide

`search_trade_items` finds items for sale on the official Path of Exile 2 trade site, cheapest first. It needs no login.

## What you can ask

- "Find a helmet with 80 life and 30% fire resistance for at most 20 exalted"
- "What does a Headhunter cost?"
- "Gloves with 10% attack speed and 60 life for up to 1 divine"

## Options

| Option | Meaning |
|--------|---------|
| `slots` | Up to 4 slots or item classes: `helmet`, `ring`, `crossbow`, `charm`, ... |
| `mods` | Mods the item must have, with their lowest value: `{"maximum life": 80}` |
| `item_name` | Exact name of a unique |
| `max_price` | Highest price, in `currency` |
| `currency` | `exalted_equivalent` (default) counts every currency by its worth. `divine`, `chaos`, ... find only items priced in that currency |
| `league` | Default: the current league |
| `limit` | Items per slot, 1 to 10 (default 5) |

## Good to know

- An item must have **all** the mods. If nothing is found, lower a value or remove a mod.
- Life, mana, energy shield, resistances and attributes count over the whole item, implicit and runes included.
- Only items with instant buyout are shown. Each search has a link that opens it on the trade site.
- The site limits how many searches you can make. When the limit is reached, the tool says how long to wait.
- "Query is too complex" means too many filters. Remove a mod, or [save a login](TRADE_AUTH_SETUP_GUIDE.md).
