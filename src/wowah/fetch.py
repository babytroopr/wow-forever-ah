"""Stage 1: download one snapshot and store the API responses exactly as received (gzipped).

Output: <data>/raw/<snapshot>/
    index.json.gz
    house-<id>.json.gz              the house's own auctions
    house-<id>-commodities.json.gz  the house's commodities
    manifest.json                   what was downloaded; written last, so its presence = complete

<snapshot> is Blizzard's Last-Modified time of the auction index, e.g. 20261212T073704Z.
If that snapshot is already on disk, nothing is downloaded.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .client import BlizzardClient
from .config import Settings

FACTIONS = ("Alliance", "Horde", "Blackwater")


@dataclass
class House:
    id: int
    href: str
    name: str | None
    faction: str  # Alliance / Horde / Blackwater / Unknown


def snapshot_id(last_modified: datetime) -> str:
    return last_modified.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def faction_from_name(name: str | None) -> str:
    """'Alliance Auction House' -> 'Alliance'. The house IDs are interleaved, so the name is the source."""
    text = (name or "").lower()
    return next((f for f in FACTIONS if f.lower() in text), "Unknown")


def find_houses(index: Any) -> list[House]:
    """House links in the auction index. Each entry looks like {key: {href}, name, id}."""
    houses: dict[int, House] = {}

    def walk(node: Any, parent: Any) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n, parent)
            return
        if not isinstance(node, dict):
            return
        href = node.get("href")
        m = re.search(r"/auctions/(\d+)", href) if isinstance(href, str) else None
        if m and int(m.group(1)) not in houses:
            entry = node if len(node) > 1 else parent  # a bare {href} describes its parent entry
            name = entry.get("name") if isinstance(entry, dict) else None
            name = name.get("en_GB") or next(iter(name.values()), None) if isinstance(name, dict) else name
            houses[int(m.group(1))] = House(int(m.group(1)), href, name, faction_from_name(name))
        for v in node.values():
            walk(v, node)

    walk(index, None)
    return sorted(houses.values(), key=lambda h: h.id)


def commodities_href(house_href: str) -> str:
    return re.sub(r"(/auctions/\d+)", r"\1/commodities", house_href, count=1)


def _write_gz(path: Path, body: bytes) -> None:
    with gzip.open(path, "wb", compresslevel=6) as f:
        f.write(body)


@dataclass
class FetchResult:
    snapshot: str
    new: bool
    path: Path


def _get_index(client: BlizzardClient, settings: Settings):
    index = client.get(f"/data/wow/ruleset/{settings.ruleset}/auctions/",  # trailing slash required
                       settings.namespace("dynamic"))
    if not index.ok:
        raise RuntimeError(f"Auction index returned HTTP {index.status}")
    if index.last_modified is None:
        raise RuntimeError("Auction index has no Last-Modified header; can't name the snapshot")
    return index


def peek_snapshot(client: BlizzardClient, settings: Settings) -> str:
    """The ID of the snapshot Blizzard is serving now. Reads only the small index."""
    return snapshot_id(_get_index(client, settings).last_modified)


def fetch_snapshot(client: BlizzardClient, settings: Settings, *, log=print) -> FetchResult:
    ns = settings.namespace("dynamic")
    index = _get_index(client, settings)
    snap = snapshot_id(index.last_modified)
    final = settings.raw_dir(snap)
    if (final / "manifest.json").exists():
        log(f"Snapshot {snap} already on disk; nothing to download.")
        return FetchResult(snap, False, final)

    houses = find_houses(index.json())
    if not houses:
        raise RuntimeError("No house links found in the auction index.")
    log(f"Snapshot {snap}: {len(houses)} houses")

    tmp = final.with_name(final.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    _write_gz(tmp / "index.json.gz", index.body)

    manifest_houses = []
    total = 0
    for h in houses:
        entry: dict[str, Any] = {"id": h.id, "name": h.name, "faction": h.faction}
        for part, href, fname in (("auctions", h.href, f"house-{h.id}.json.gz"),
                                  ("commodities", commodities_href(h.href), f"house-{h.id}-commodities.json.gz")):
            r = client.get(href, ns)
            _write_gz(tmp / fname, r.body)
            total += len(r.body)
            entry[part] = {
                "file": fname, "status": r.status, "bytes": len(r.body),
                "last_modified": r.last_modified.isoformat() if r.last_modified else None,
            }
        manifest_houses.append(entry)
        log(f"  house {h.id} {h.faction:<10} "
            f"{entry['auctions']['bytes'] / 1e6:5.1f} MB + {entry['commodities']['bytes'] / 1e6:4.1f} MB commodities"
            + ("" if entry["auctions"]["status"] == 200 and entry["commodities"]["status"] == 200
               else f"  (HTTP {entry['auctions']['status']}/{entry['commodities']['status']})"))

    manifest = {
        "snapshot": snap,
        "index_last_modified": index.last_modified.isoformat(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "region": settings.region,
        "ruleset": settings.ruleset,
        "total_bytes": total,
        "houses": manifest_houses,
    }
    (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    tmp.rename(final)
    stored = sum(p.stat().st_size for p in final.iterdir())
    log(f"Downloaded {total / 1e6:.1f} MB, stored {stored / 1e6:.1f} MB (gzip) in {final}")
    return FetchResult(snap, True, final)
