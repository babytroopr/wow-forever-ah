"""Blizzard API access: login and GET with retries. Knows nothing about auctions."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

TOKEN_URL = "https://oauth.battle.net/token"
RETRY_STATUSES = {429, 500, 502, 503, 504}


@dataclass
class ApiResponse:
    status: int
    body: bytes  # exactly what the API sent (decompressed)
    last_modified: datetime | None

    @property
    def ok(self) -> bool:
        return self.status == 200

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


class BlizzardClient:
    """Thread-safe: one instance can be shared by several worker threads."""

    def __init__(self, client_id: str, client_secret: str, host: str, locale: str,
                 *, tries: int = 4, timeout: float = 120.0,
                 transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        self._auth = (client_id, client_secret)
        self._host = host
        self._locale = locale
        self._tries = tries
        self._sleep = sleep
        self._http = httpx.Client(timeout=timeout, transport=transport, follow_redirects=True)
        self._token: str | None = None
        self._token_lock = threading.Lock()

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> BlizzardClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _get_token(self, force: bool = False) -> str:
        with self._token_lock:
            if self._token is None or force:
                r = self._http.post(TOKEN_URL, auth=self._auth, data={"grant_type": "client_credentials"})
                if r.status_code != 200:
                    raise RuntimeError(f"Login failed: HTTP {r.status_code} {r.text[:200]}")
                self._token = r.json()["access_token"]
            return self._token

    def get(self, path_or_url: str, namespace: str) -> ApiResponse:
        """GET a path ('/data/wow/...') or a full href. Retries on 429/5xx and network errors."""
        url = path_or_url if path_or_url.startswith("http") else self._host + path_or_url
        params = {"namespace": namespace, "locale": self._locale}
        token = self._get_token()
        for attempt in range(1, self._tries + 1):
            try:
                r = self._http.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
            except httpx.TransportError:
                if attempt == self._tries:
                    raise
                self._sleep(2 ** attempt)
                continue
            if r.status_code == 401 and attempt < self._tries:  # token expired
                token = self._get_token(force=True)
                continue
            if r.status_code in RETRY_STATUSES and attempt < self._tries:
                self._sleep(2 ** attempt)
                continue
            lm = r.headers.get("last-modified")
            return ApiResponse(r.status_code, r.content, parsedate_to_datetime(lm) if lm else None)
        raise AssertionError("unreachable")
