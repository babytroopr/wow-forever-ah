"""Stage 4: item names, kept in one shared cache table (<data>/items.parquet).

About half the Forever item IDs return 404 from the Forever item data, but exist with the same
ID in Blizzard's other item namespaces. Tried in this order (Classic Era matched Forever's
names best). An ID no source knows is stored with name = null so it isn't looked up again.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import polars as pl

from .client import BlizzardClient
from .config import Settings

ITEMS_SCHEMA = {"item_id": pl.Int32, "name": pl.String, "source": pl.String,
                "checked_at": pl.Datetime("us", "UTC")}


def _namespaces(settings: Settings) -> list[tuple[str, str]]:
    """(source label, namespace), in lookup order."""
    return [
        ("forever", settings.namespace("static")),
        ("classic-era", settings.namespace("static-classic1x")),
        ("classic", settings.namespace("static-classic")),
        ("retail", f"static-{settings.region}"),
    ]


def empty_items() -> pl.DataFrame:
    return pl.DataFrame(schema=ITEMS_SCHEMA)


def load_items(path: Path, legacy_json: Path | None = None) -> pl.DataFrame:
    """The name cache. On first use, imports the old Node script's item-names.json if present."""
    if path.exists():
        return pl.read_parquet(path)
    if legacy_json and legacy_json.exists():
        raw = json.loads(legacy_json.read_text(encoding="utf-8"))
        items = raw.get("items", {}) if raw.get("version") == 2 else {
            k: {"name": v, "source": "forever"} for k, v in raw.items() if isinstance(v, str)}
        now = datetime.now(timezone.utc)
        rows = [{"item_id": int(k), "name": (v or {}).get("name"), "source": (v or {}).get("source"),
                 "checked_at": now} for k, v in items.items()]
        return pl.DataFrame(rows, schema=ITEMS_SCHEMA) if rows else empty_items()
    return empty_items()


def save_items(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.partial")
    df.sort("item_id").write_parquet(tmp)
    tmp.replace(path)


def _name_of(body) -> str | None:
    n = (body or {}).get("name")
    if isinstance(n, dict):
        return n.get("en_GB") or next(iter(n.values()), None)
    return n


def lookup_one(client: BlizzardClient, item_id: int, namespaces: list[tuple[str, str]]) -> dict | None:
    """Returns a cache row, or None if a source had an error (so it's retried next time)."""
    all_404 = True
    for source, ns in namespaces:
        r = client.get(f"/data/wow/item/{item_id}", ns)
        if r.ok:
            return {"item_id": item_id, "name": _name_of(r.json()) or "", "source": source}
        if r.status != 404:
            all_404 = False
    return {"item_id": item_id, "name": None, "source": None} if all_404 else None


def update_items(client: BlizzardClient, settings: Settings, items: pl.DataFrame,
                 item_ids: Iterable[int], *, limit: int = 2000, workers: int = 10, log=print) -> pl.DataFrame:
    """Look up IDs not yet in the cache (at most `limit`), in the order given."""
    known = set(items["item_id"].to_list())
    todo = [i for i in dict.fromkeys(item_ids) if i not in known][:limit]
    if not todo:
        return items
    namespaces = _namespaces(settings)

    def work(item_id: int):
        try:
            return lookup_one(client, item_id, namespaces)
        except Exception:  # network trouble: retry next run
            return None

    with ThreadPoolExecutor(workers) as pool:
        rows = [r for r in pool.map(work, todo) if r]
    now = datetime.now(timezone.utc)
    new = pl.DataFrame([{**r, "checked_at": now} for r in rows], schema=ITEMS_SCHEMA)
    by_source = new.group_by("source").len().sort("len", descending=True)
    found = ", ".join(f"{n} {s}" for s, n in by_source.iter_rows() if s) or "none"
    log(f"Item names: looked up {len(todo)} (found: {found}; "
        f"not found anywhere: {new['name'].null_count()}; errors, retry later: {len(todo) - len(rows)})")
    return pl.concat([items, new])
