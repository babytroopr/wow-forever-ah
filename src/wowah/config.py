"""Settings and file locations. The only module that reads the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_DIR / "data"  # override with WOWAH_DATA_DIR

LOCALES = {"eu": "en_GB", "us": "en_US", "kr": "ko_KR", "tw": "zh_TW"}


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    region: str = "eu"
    ruleset: int = 1  # 1 = PvP. Every ruleset returns the same AH data.
    data_dir: Path = DEFAULT_DATA_DIR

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
    return Settings(client_id=client_id, client_secret=client_secret, **overrides)
