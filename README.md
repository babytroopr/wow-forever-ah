# wowah – WoW: Forever auction house snapshots

Collects hourly auction house snapshots from the Blizzard **WoW: Forever** API (EU, ruleset 1),
stores them losslessly and turns them into per-item price statistics by faction
(Alliance, Horde, Blackwater).

There's no official documentation for the Forever API; things that turned out to matter:

- Auction index: `/data/wow/ruleset/{id}/auctions/` (the trailing slash is required). Every ruleset returns the same data.
- Each of the 15 houses has two parts: `/auctions/{id}` (gear, priced by buyout) and `/auctions/{id}/commodities` (stackables, priced per unit). Both are needed.
- Faction comes from the house name; house IDs are interleaved.
- Data updates hourly at :37 UTC (`Last-Modified` header).
- About half the item IDs 404 in `static-forever-*`; the same IDs resolve in `static-classic1x-*`, `static-classic-*` or `static-*`.

## Pipeline

Each stage reads the previous stage's files and writes its own; only `client`, `fetch`, `names`
and `sync` use the network.

| Module | Reads | Writes |
|---|---|---|
| `client.py` | – | Blizzard login and GET with retries |
| `fetch.py` | API | `raw/<snapshot>/` – API responses, gzipped, plus `manifest.json` |
| `sync.py` | GitHub artifacts | `raw/<snapshot>/` – snapshots collected by GitHub Actions |
| `parse.py` | raw | `auctions/<snapshot>.parquet` – one row per auction |
| `stats.py` | auctions | `stats/<snapshot>.parquet` – per item and faction |
| `names.py` | API | `items.parquet` – item name cache |
| `export.py` | stats + names | `exports/<snapshot>.csv` |
| `cli.py` | – | wires the stages together |

`<snapshot>` is Blizzard's update time in UTC, e.g. `20261212T073704Z`, so the same hour collected
twice is recognised and skipped.

## Usage

Requires [uv](https://docs.astral.sh/uv/). Put credentials in `.env` (never committed):

```
BLIZZARD_CLIENT_ID=...
BLIZZARD_CLIENT_SECRET=...
WOWAH_GITHUB_REPO=owner/name      # optional, for `wowah sync`
WOWAH_GITHUB_TOKEN=...            # optional, fine-grained: Actions read/write on that repo
```

```
uv run wowah run      # fetch, then process every snapshot not processed yet
uv run wowah sync     # copy snapshots collected by GitHub Actions, then delete them there
uv run wowah list     # snapshots on disk
uv run pytest         # tests on fake data
```

## Cloud collection

`.github/workflows/snapshot.yml` runs `wowah fetch` when triggered (hourly at :40 by an external
cron service calling `workflow_dispatch`) and keeps the snapshot as an artifact for one day.
Needs repository secrets `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET`.
