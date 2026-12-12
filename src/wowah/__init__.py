"""WoW: Forever auction house snapshots.

Pipeline (each stage reads the previous stage's files and writes its own):

    fetch  -> <data>/raw/<snapshot>/        exact API responses, gzipped
    parse  -> <data>/auctions/<snapshot>.parquet   one row per auction
    names  -> <data>/items.parquet         item_id -> name (shared cache)
    stats  -> <data>/stats/<snapshot>.parquet      per item and faction
    export -> exports/<snapshot>.csv       stats + names, for Excel
"""
