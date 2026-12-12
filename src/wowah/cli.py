"""Command line: `uv run wowah <command>`.

    wowah fetch    download the current snapshot if it isn't on disk yet
    wowah peek     print the ID of the snapshot Blizzard is serving now (reads only the index)
    wowah sync     copy snapshots collected by GitHub Actions to this PC, then delete them there
    wowah list     snapshots on disk
"""

from __future__ import annotations

import argparse
import sys

from . import fetch, sync
from .client import BlizzardClient
from .config import Settings, load_settings


def _client(s: Settings) -> BlizzardClient:
    return BlizzardClient(s.client_id, s.client_secret, s.host, s.locale)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="wowah", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "peek", "sync", "list"):
        sub.add_parser(name)
    args = p.parse_args(argv)
    s = load_settings()

    if args.cmd == "list":
        for snap in s.snapshots():
            print(snap)
    elif args.cmd == "peek":
        with _client(s) as c:
            print(fetch.peek_snapshot(c, s))
    elif args.cmd == "fetch":
        with _client(s) as c:
            fetch.fetch_snapshot(c, s)
    elif args.cmd == "sync":
        if not (s.github_repo and s.github_token):
            print("Sync not set up (WOWAH_GITHUB_REPO / WOWAH_GITHUB_TOKEN missing in .env); skipping.")
            return
        with sync.GitHubArtifacts(s.github_repo, s.github_token) as gh:
            result = sync.sync(gh, s)
        sys.exit(1 if result.failed else 0)


if __name__ == "__main__":
    main()
