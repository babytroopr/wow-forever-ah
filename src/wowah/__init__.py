"""WoW: Forever auction house snapshot collection.

    fetch -> <data>/raw/<snapshot>/   exact API responses, gzipped, plus manifest.json
    sync  -> <data>/raw/<snapshot>/   snapshots collected by GitHub Actions, copied home

<snapshot> is Blizzard's update time (Last-Modified of the auction index), e.g. 20261212T073704Z.
Processing the raw files is left to whoever uses the data.
"""
