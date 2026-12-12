"""Settings and file locations. The only module that reads the environment."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[2]
# The 1 TB HDD on the home PC; elsewhere (e.g. GitHub Actions) a folder in the project.
DEFAULT_DATA_DIR = Path(r"E:\wow-forever-ah") if sys.platform == "win32" else PROJECT_DIR / "data"

LOCALES = {"eu": "en_GB", "us": "en_US", "kr": "ko_KR", "tw": "zh_TW"}


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    region: str = "eu"
    ruleset: int = 1  # 1 = PvP. Every ruleset returns the same AH data.
    data_dir: Path = DEFAULT_DATA_DIR
    export_dir: Path = PROJECT_DIR / "exports"
    github_repo: str | None = None   # "owner/name": where cloud snapshots are buffered as artifacts
    github_token: str | None = None  # fine-grained token, Actions read/write on that repo only

    @property
    def locale(self) -> str:
        return LOCALES.get(self.region, "en_US")

    @property
    def host(self) -> str:
        return f"https://{self.region}.api.blizzard.com"

    def namespace(self, kind: str) -> str:
        """kind: 'static', 'dynamic', or an item-data fallback such as 'static-classic1x'."""
        if kind in ("static", "dynamic", "profile"):
            return f"{kind}-forever-{self.region}"
        return f"{kind}-{self.region}"

    # --- where each stage keeps its files ---
    def raw_dir(self, snapshot: str) -> Path:
        return self.data_dir / "raw" / snapshot

    def auctions_file(self, snapshot: str) -> Path:
        return self.data_dir / "auctions" / f"{snapshot}.parquet"

    def stats_file(self, snapshot: str) -> Path:
        return self.data_dir / "stats" / f"{snapshot}.parquet"

    @property
    def items_file(self) -> Path:
        return self.data_dir / "items.parquet"

    def export_file(self, snapshot: str) -> Path:
        return self.export_dir / f"ah-{self.region}-ruleset{self.ruleset}-{snapshot}.csv"

    def snapshots(self) -> list[str]:
        """Complete raw snapshots on disk, oldest first."""
        root = self.data_dir / "raw"
        if not root.exists():
            return []
        return sorted(p.name for p in root.iterdir() if (p / "manifest.json").exists())


def load_settings(**overrides) -> Settings:
    """Read credentials from .env in the project folder (or the environment)."""
    load_dotenv(PROJECT_DIR / ".env", override=False)
    client_id = os.environ.get("BLIZZARD_CLIENT_ID")
    client_secret = os.environ.get("BLIZZARD_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise SystemExit(
            "Missing BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET. "
            "Put them in .env in the project folder or set them as environment variables."
        )
    if data_dir := os.environ.get("WOWAH_DATA_DIR"):
        overrides.setdefault("data_dir", Path(data_dir))
    overrides.setdefault("github_repo", os.environ.get("WOWAH_GITHUB_REPO"))
    overrides.setdefault("github_token", os.environ.get("WOWAH_GITHUB_TOKEN"))
    return Settings(client_id=client_id, client_secret=client_secret, **overrides)
