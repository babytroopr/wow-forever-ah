"""Stage 5: stats + item names -> CSV for Excel. No network."""

from __future__ import annotations

from pathlib import Path

import polars as pl

COLUMNS = ["faction", "item_id", "pet_species_id", "item_name", "name_source", "name_status",
           "listings", "total_quantity", "min_unit_price", "median_unit_price", "min_gold", "median_gold"]


def with_names(stats: pl.DataFrame, items: pl.DataFrame) -> pl.DataFrame:
    named = stats.join(
        items.select("item_id", item_name="name", name_source="source", _known=pl.lit(True)),
        on="item_id", how="left",
    )
    return named.with_columns(
        name_status=pl.when(pl.col("_known").is_null()).then(pl.lit("not_looked_up"))
        .when(pl.col("item_name").is_null()).then(pl.lit("not_found"))
        .otherwise(pl.lit("ok")),
        min_gold=(pl.col("min_unit_price") / 10_000).round(2),
        median_gold=(pl.col("median_unit_price") / 10_000).round(2),
    ).drop("_known")


def write_csv(stats: pl.DataFrame, items: pl.DataFrame, path: Path) -> pl.DataFrame:
    table = with_names(stats, items).select(COLUMNS)
    path.parent.mkdir(parents=True, exist_ok=True)
    # UTF-8 with BOM so Excel shows accented names correctly
    table.write_csv(path, include_bom=True)
    return table
