"""Stage 3: auctions table -> per item and faction statistics. No network, no files: pure polars.

For each faction and item (battle pets split by species):
    listings           number of auctions
    total_quantity     sum of quantities
    min_unit_price     lowest price per unit (copper)
    median_unit_price  quantity-weighted median price per unit: half the units are at or below it
Price per unit = unit_price (commodities), otherwise buyout / quantity rounded.
Auctions without a price (bid only) count towards listings and quantity, not prices.
"""

from __future__ import annotations

import polars as pl

KEYS = ["snapshot", "faction", "item_id", "pet_species_id"]


def unit_price_expr() -> pl.Expr:
    return (
        pl.when(pl.col("unit_price").is_not_null()).then(pl.col("unit_price"))
        .when(pl.col("buyout").is_not_null() & (pl.col("quantity") > 0))
        .then((pl.col("buyout") / pl.col("quantity")).round(0).cast(pl.Int64))
        .otherwise(None)
    )


def compute_stats(auctions: pl.DataFrame | pl.LazyFrame) -> pl.DataFrame:
    lf = auctions.lazy().with_columns(
        price=unit_price_expr(),
        qty=pl.col("quantity").fill_null(1).clip(lower_bound=1),
    ).with_columns(
        priced_qty=pl.when(pl.col("price").is_not_null()).then(pl.col("qty")).otherwise(0),
    )
    # Weighted median: sort a group's prices, walk the cumulative quantity, take the first price
    # where at least half of the priced units are covered.
    by_price_qty = pl.col("priced_qty").sort_by("price", nulls_last=True)
    median = (
        pl.col("price").sort_by("price", nulls_last=True)
        .filter((by_price_qty.cum_sum() * 2 >= by_price_qty.sum()) & (by_price_qty > 0))
        .first()
    )
    return (
        lf.group_by(KEYS)
        .agg(
            listings=pl.len().cast(pl.Int32),
            total_quantity=pl.col("qty").sum().cast(pl.Int64),
            min_unit_price=pl.col("price").min(),
            median_unit_price=median,
        )
        .sort(["snapshot", "faction", "listings", "item_id"], descending=[False, False, True, False])
        .collect()
    )
