# wowah – WoW: Forever auction house snapshot collection

> **Credit:** the knowledge of how the WoW: Forever API works comes from the community thread
> [**"WoW: Forever API: what works so far, plus a TS client"**](https://us.forums.blizzard.com/en/blizzard/t/wow-forever-api-what-works-so-far-plus-a-ts-client/60334)
> on the Blizzard API Discussion forum, started on 5 November 2026 by **vman-2993**, and from its
> participants. It documents the endpoints, namespaces and rulesets that replace realms, the auction
> house index (including the required trailing slash), per-house commodities, empty houses and
> missing item data, and links a TypeScript client, `blizzard_api` by **Pinta365**
> ([JSR `@pinta365/blizzard-api`](https://jsr.io/@pinta365/blizzard-api)). This project only builds a
> collection tool on top of their findings. `test-forever-api.mjs` checks the behaviour reported in
> that thread.

Fetches hourly auction house snapshots from the Blizzard **WoW: Forever** API (EU, ruleset 1):
the API responses exactly as received, one folder per Blizzard update. Fetching only; what happens
to the data afterwards isn't part of this repository.

There's no official documentation for the Forever API; things that turned out to matter:

- Auction index: `/data/wow/ruleset/{id}/auctions/` (the trailing slash is required). Every ruleset returns the same data.
- Each of the 15 houses has two parts: `/auctions/{id}` (gear, priced by buyout) and `/auctions/{id}/commodities` (stackables, priced per unit). Both are needed.
- Faction comes from the house name; house IDs are interleaved.
- Data updates about hourly (`Last-Modified` header).

## Modules

| Module | Job |
|---|---|
| `client.py` | Blizzard login and GET with retries |
| `fetch.py` | Writes `raw/<snapshot>/`: API responses, gzipped, plus `manifest.json`. `peek` reads only the index. |
| `config.py` | Settings and paths |
| `cli.py` | `wowah fetch \| peek \| list` |

`<snapshot>` is Blizzard's update time in UTC, e.g. `20261212T073704Z`, so the same update
collected twice is recognised and skipped.

## Usage

Requires [uv](https://docs.astral.sh/uv/). Put credentials in `.env` (never committed):

```
BLIZZARD_CLIENT_ID=...
BLIZZARD_CLIENT_SECRET=...
WOWAH_DATA_DIR=...                # optional, where raw/ goes (default ./data)
```

```
uv run wowah fetch    # download the current snapshot if it isn't on disk yet
uv run wowah list     # snapshots on disk
uv run pytest         # tests on fake data
```

## Cloud fetching

`.github/workflows/snapshot.yml` is triggered every 30 minutes by an external cron service
(`workflow_dispatch`). It reads the current snapshot ID, skips if that snapshot was already
fetched (marker in the Actions cache), otherwise runs `wowah fetch` and uploads the raw snapshot
to Google Drive with [rclone](https://rclone.org) (pinned version, checksum-verified). If the
upload fails, the snapshot is kept as a 1-day workflow artifact instead and the run is marked
failed, so GitHub sends a notification.

Repository secrets: `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`, and `RCLONE_CONF`: the
contents of an rclone config with a Google Drive remote named `gdrive`. Use your own Google
OAuth client (app published "In production"; in "Testing", Google expires the key after 7 days)
and the `drive.file` scope, so the key can only reach files rclone itself created.

## In-game addon: `addons/WowahVendors`

Records, each time you open a vendor: the vendor (NPC ID, name, map position), every item it sells
(price, stack size, stock, token costs), and on every visit the limited-stock counts. It also notes
your reputation standings, since they change the prices shown. No character or account names.
Data stays in the game's SavedVariables (`WowahVendorsDB`); `/wv` shows what's recorded.
Install by copying or linking the folder into `_forever_\Interface\AddOns\`.

## In-game addon: `addons/WowahLedger`

Records every change in your gold with what caused it (vendor buys and sells, repairs, mail, auction
deposits and purchases, trades, flights, training, quests, loot), auction house posts, bids and
cancels, the auction house mails you receive (sales, purchases, expiries, cancellations, with
price, deposit, cut and the other player), and what you hold in bags, bank and mail. Per character,
in the game's SavedVariables (`WowahLedgerDB`). `/wl` opens a summary window: gold in and out by category for today, 7 and 30 days.

## In-game addon: `addons/WowahLoot`

Records every loot window: where you were (map position, zone), what the loot came from (creature,
herb or ore node, chest, container, fishing; with the creature's ID, and name and level when it's
your target), the spell that opened it (Skinning, Mining, …), each item and the coin. Also records
every item you receive through a chat message (loot, quest rewards and other pushed items,
crafting) and which window was open, and the consumables you use and items you destroy. Per character, in the game's SavedVariables (`WowahLootDB`);
`/wloot` shows the counts.

## In-game addon: `addons/WowahItems`

Asks the game about a list of item IDs and records each item's name, quality, category and vendor price,
for items the API has no data for. Put the IDs in `ItemIDs.lua` (see the top of `WowahItems.lua`). It runs
10 seconds after login; `/witems` shows the counts and `/witems retry` asks again about items the game
didn't know. Data stays in the game's SavedVariables (`WowahItemsDB`).
