"""Command line: `uv run wowah <command>`. Only this module wires the stages together.

    wowah run      fetch, then parse/stats/names/export every snapshot not processed yet
    wowah fetch    download the current snapshot if it isn't on disk yet
    wowah peek     print the ID of the snapshot Blizzard is serving now (reads only the index)
    wowah sync     copy snapshots collected by GitHub Actions to this PC, then delete them there
    wowah parse    raw -> auctions table   (--snapshot ID, --all to redo every snapshot)
    wowah stats    auctions -> stats       (--snapshot ID, --all)
    wowah names    look up item names for the latest snapshot's items
    wowah export   CSV of the latest (or --snapshot) stats with names
    wowah list     snapshots on disk
"""

from __future__ import annotations

import argparse
import sys
import time

import polars as pl

from . import export, fetch, names, parse, stats, sync
from .client import BlizzardClient
from .config import PROJECT_DIR, Settings, load_settings


def _client(s: Settings) -> BlizzardClient:
    return BlizzardClient(s.client_id, s.client_secret, s.host, s.locale)


def _targets(s: Settings, args) -> list[str]:
    snaps = s.snapshots()
    if not snaps:
        sys.exit(f"No snapshots in {s.data_dir / 'raw'} yet. Run `wowah fetch` first.")
    if getattr(args, "all", False):
        return snaps
    if args.snapshot:
        if args.snapshot not in snaps:
            sys.exit(f"Snapshot {args.snapshot} not found.")
        return [args.snapshot]
    return snaps[-1:]


def do_parse(s: Settings, snap: str) -> pl.DataFrame:
    t = time.perf_counter()
    df = parse.parse_snapshot(s.raw_dir(snap))
    parse.write_auctions(df, s.auctions_file(snap))
    by_kind = dict(df.group_by("kind").len().iter_rows())
    print(f"Parsed {snap}: {df.height:,} auctions ({by_kind.get('auction', 0):,} house + "
          f"{by_kind.get('commodity', 0):,} commodities) in {time.perf_counter() - t:.1f} s "
          f"-> {s.auctions_file(snap).stat().st_size / 1e6:.1f} MB")
    return df


def do_stats(s: Settings, snap: str) -> pl.DataFrame:
    path = s.auctions_file(snap)
    if not path.exists():
        do_parse(s, snap)
    st = stats.compute_stats(pl.scan_parquet(path))
    s.stats_file(snap).parent.mkdir(parents=True, exist_ok=True)
    st.write_parquet(s.stats_file(snap))
    per_faction = ", ".join(f"{f} {n}" for f, n in st.group_by("faction").len().sort("faction").iter_rows())
    print(f"Stats {snap}: distinct items per faction: {per_faction}")
    return st


def do_names(s: Settings, client: BlizzardClient, st: pl.DataFrame, limit: int) -> pl.DataFrame:
    items = names.load_items(s.items_file, legacy_json=PROJECT_DIR / "item-names.json")
    # most-listed items first, so a limited run covers what matters
    ids = (st.group_by("item_id").agg(pl.col("listings").sum())
           .sort("listings", descending=True)["item_id"].to_list())
    items = names.update_items(client, s, items, ids, limit=limit)
    names.save_items(items, s.items_file)
    named = items.filter(pl.col("name").is_not_null())["item_id"]
    print(f"Item names: {st['item_id'].is_in(named.to_list()).sum()} of {st.height} rows named; "
          f"cache has {items.height} IDs")
    return items


def do_export(s: Settings, snap: str, st: pl.DataFrame, items: pl.DataFrame) -> None:
    out = s.export_file(snap)
    export.write_csv(st, items, out)
    print(f"Saved {out}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="wowah", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("run", "fetch", "peek", "sync", "parse", "stats", "names", "export", "list"):
        sp = sub.add_parser(name)
        if name in ("parse", "stats", "export", "names"):
            sp.add_argument("--snapshot", help="snapshot ID, e.g. 20261212T073704Z (default: latest)")
        if name in ("parse", "stats"):
            sp.add_argument("--all", action="store_true", help="every snapshot on disk")
        if name in ("run", "names"):
            sp.add_argument("--names", type=int, default=2000, help="max new item IDs to look up")
        if name == "run":
            sp.add_argument("--force", action="store_true", help="also redo the latest snapshot if already processed")
    args = p.parse_args(argv)
    s = load_settings()

    if args.cmd == "list":
        for snap in s.snapshots():
            print(snap, "parsed" if s.auctions_file(snap).exists() else "")
        return

    if args.cmd == "peek":
        with _client(s) as c:
            print(fetch.peek_snapshot(c, s))
        return

    if args.cmd == "fetch":
        with _client(s) as c:
            fetch.fetch_snapshot(c, s)
        return

    if args.cmd == "sync":
        if not (s.github_repo and s.github_token):
            print("Sync not set up (WOWAH_GITHUB_REPO / WOWAH_GITHUB_TOKEN missing in .env); skipping.")
            return
        with sync.GitHubArtifacts(s.github_repo, s.github_token) as gh:
            result = sync.sync(gh, s)
        sys.exit(1 if result.failed else 0)

    if args.cmd == "run":
        with _client(s) as c:
            fetch.fetch_snapshot(c, s)
            # Every snapshot without an auctions table yet: this run's, and any synced from the cloud
            todo = [snap for snap in s.snapshots() if not s.auctions_file(snap).exists()]
            if args.force and s.snapshots() and s.snapshots()[-1] not in todo:
                todo.append(s.snapshots()[-1])
            if not todo:
                return
            all_stats = {}
            for snap in todo:
                do_parse(s, snap)
                all_stats[snap] = do_stats(s, snap)
            items = do_names(s, c, pl.concat(all_stats.values()), args.names)
        for snap, st in all_stats.items():
            do_export(s, snap, st, items)
        return

    if args.cmd == "parse":
        for snap in _targets(s, args):
            do_parse(s, snap)
    elif args.cmd == "stats":
        for snap in _targets(s, args):
            do_stats(s, snap)
    elif args.cmd in ("names", "export"):
        snap = _targets(s, args)[0]
        st = pl.read_parquet(s.stats_file(snap)) if s.stats_file(snap).exists() else do_stats(s, snap)
        if args.cmd == "names":
            with _client(s) as c:
                do_names(s, c, st, args.names)
        else:
            do_export(s, snap, st, names.load_items(s.items_file, legacy_json=PROJECT_DIR / "item-names.json"))


if __name__ == "__main__":
    main()
