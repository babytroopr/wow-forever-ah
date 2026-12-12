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

Collects hourly auction house snapshots from the Blizzard **WoW: Forever** API (EU, ruleset 1)
and stores the API responses losslessly (gzipped), one folder per Blizzard update.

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
| `sync.py` | Copies snapshots collected in the cloud to `raw/<snapshot>/`: from Google Drive (via rclone), plus any fallback GitHub artifacts, which it then deletes |
| `config.py` | Settings and paths |
| `cli.py` | `wowah fetch \| peek \| sync \| list` |

`<snapshot>` is Blizzard's update time in UTC, e.g. `20261212T073704Z`, so the same update
collected twice is recognised and skipped.

## Usage

Requires [uv](https://docs.astral.sh/uv/). Put credentials in `.env` (never committed):

```
BLIZZARD_CLIENT_ID=...
BLIZZARD_CLIENT_SECRET=...
WOWAH_GITHUB_REPO=owner/name      # optional, for `wowah sync` of fallback artifacts
WOWAH_GITHUB_TOKEN=...            # optional, fine-grained: Actions read/write on that repo
WOWAH_DRIVE_REMOTE=gdrive:folder  # optional, default gdrive:wow-forever-ah
WOWAH_RCLONE_CONFIG=...           # optional, default ~/.config/rclone/rclone.conf
WOWAH_DATA_DIR=...                # optional, where raw/ goes
```

```
uv run wowah fetch    # download the current snapshot if it isn't on disk yet
uv run wowah sync     # copy snapshots collected in the cloud (Drive + fallback artifacts)
uv run wowah list     # snapshots on disk
uv run pytest         # tests on fake data
```

`scripts/scheduled-run.ps1` runs sync + fetch (for Windows Task Scheduler) and then
`scripts/after-collect.ps1` if present, for your own processing.

## Cloud collection

`.github/workflows/snapshot.yml` is triggered every 30 minutes by an external cron service
(`workflow_dispatch`). It reads the current snapshot ID, skips if that snapshot was already
saved (marker in the Actions cache), otherwise runs `wowah fetch` and uploads the snapshot to Google Drive
with [rclone](https://rclone.org) (pinned version, checksum-verified). If the upload fails, the
snapshot is kept as a 1-day workflow artifact instead and the run is marked failed, so GitHub
sends a notification.

Repository secrets: `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`, and `RCLONE_CONF`: the
contents of an rclone config with a Google Drive remote named `gdrive`. Use your own Google
OAuth client (app published "In production"; in "Testing", Google expires the key after 7 days)
and the `drive.file` scope, so the key can only reach files rclone itself created.
