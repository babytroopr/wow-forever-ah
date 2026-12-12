"""Command line: `uv run wowah <command>`.

    wowah fetch    download the current snapshot if it isn't on disk yet
    wowah peek     print the ID of the snapshot Blizzard is serving now (reads only the index)
    wowah sync     copy snapshots collected in the cloud (Google Drive, plus any fallback
                   GitHub artifacts) to this PC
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
        failed = False
        if s.rclone_config.exists():
            drive = sync.DriveStore(s.drive_remote, s.rclone_config, s.rclone_exe)
            try:
                failed |= bool(sync.sync_drive(drive, s).failed)
            except Exception as e:  # e.g. rclone missing or Drive unreachable; artifacts still sync
                print(f"Drive sync failed: {e}")
                failed = True
        else:
            print(f"Drive sync not set up (no rclone config at {s.rclone_config}); skipping.")
        if s.github_repo and s.github_token:
            with sync.GitHubArtifacts(s.github_repo, s.github_token) as gh:
                failed |= bool(sync.sync(gh, s).failed)
        else:
            print("Artifact sync not set up (WOWAH_GITHUB_REPO / WOWAH_GITHUB_TOKEN missing in .env); skipping.")
        sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
