"""Stage 2: raw snapshot folder -> one table with one row per auction (Parquet).

No network access. Reads only <data>/raw/<snapshot>/ and its manifest.
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import polars as pl

SCHEMA = {
    "snapshot": pl.String,
    "snapshot_time": pl.Datetime("us", "UTC"),
    "house_id": pl.Int16,
    "faction": pl.String,
    "kind": pl.String,            # "auction" (house) or "commodity"
    "auction_id": pl.Int64,
    "item_id": pl.Int32,
    "pet_species_id": pl.Int32,   # battle pets share one cage item ID
    "quantity": pl.Int32,
    "unit_price": pl.Int64,       # copper; commodities only
    "buyout": pl.Int64,           # copper, whole stack; house auctions
    "bid": pl.Int64,
    "time_left": pl.String,
    "bonus_lists": pl.List(pl.Int32),
    "context": pl.Int32,
    "item_extra": pl.String,      # any other item fields (modifiers, pet details) as JSON
}
_ITEM_KNOWN = {"id", "pet_species_id", "bonus_lists", "context"}


def auction_rows(auctions: Iterable[dict[str, Any]], house_id: int, faction: str, kind: str
                 ) -> dict[str, list]:
    """Turn API auction objects into column lists. Pure function."""
    cols: dict[str, list] = {k: [] for k in SCHEMA if k not in ("snapshot", "snapshot_time")}
    for a in auctions:
        item = a.get("item") or {}
        extra = {k: v for k, v in item.items() if k not in _ITEM_KNOWN}
        cols["house_id"].append(house_id)
        cols["faction"].append(faction)
        cols["kind"].append(kind)
        cols["auction_id"].append(a.get("id"))
        cols["item_id"].append(item.get("id"))
        cols["pet_species_id"].append(item.get("pet_species_id"))
        cols["quantity"].append(a.get("quantity"))
        cols["unit_price"].append(a.get("unit_price"))
        cols["buyout"].append(a.get("buyout"))
        cols["bid"].append(a.get("bid"))
        cols["time_left"].append(a.get("time_left"))
        cols["bonus_lists"].append(item.get("bonus_lists"))
        cols["context"].append(item.get("context"))
        cols["item_extra"].append(json.dumps(extra, separators=(",", ":")) if extra else None)
    return cols


def _read_gz_json(path: Path) -> Any:
    with gzip.open(path, "rb") as f:
        try:
            return json.load(f)
        except ValueError:
            return None


def parse_snapshot(raw_dir: Path) -> pl.DataFrame:
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    snap = manifest["snapshot"]
    snap_time = datetime.fromisoformat(manifest["index_last_modified"])
    frames = []
    for h in manifest["houses"]:
        for part, kind in (("auctions", "auction"), ("commodities", "commodity")):
            info = h.get(part)
            if not info or info["status"] != 200:
                continue
            body = _read_gz_json(raw_dir / info["file"]) or {}
            cols = auction_rows(body.get("auctions") or [], h["id"], h["faction"], kind)
            if cols["auction_id"]:
                frames.append(pl.DataFrame(cols, schema={k: v for k, v in SCHEMA.items() if k in cols}))
    df = pl.concat(frames) if frames else pl.DataFrame(schema={k: v for k, v in SCHEMA.items()
                                                                if k not in ("snapshot", "snapshot_time")})
    return df.with_columns(
        pl.lit(snap, pl.String).alias("snapshot"),
        pl.lit(snap_time, pl.Datetime("us", "UTC")).alias("snapshot_time"),
    ).select(list(SCHEMA))


def write_auctions(df: pl.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.partial")
    df.write_parquet(tmp, compression="zstd")
    tmp.replace(path)
