"""Copy snapshots collected by GitHub Actions to this PC.

Each cloud run uploads one raw snapshot folder as a workflow artifact named "snapshot-<id>".
`sync` downloads every such artifact that isn't on disk yet, unpacks it into <data>/raw/<id>/
(the same layout `fetch` writes), and then deletes the artifact on GitHub. An artifact is only
deleted once its snapshot is safely on disk (or was there already).

No Blizzard access and no parsing: this only moves files.
"""

from __future__ import annotations

import io
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import Settings

API = "https://api.github.com"
PREFIX = "snapshot-"


@dataclass
class Artifact:
    id: int
    snapshot: str
    expired: bool


class GitHubArtifacts:
    def __init__(self, repo: str, token: str, *, transport: httpx.BaseTransport | None = None,
                 tries: int = 4, sleep=time.sleep):
        self._repo = repo
        self._tries = tries
        self._sleep = sleep
        # httpx drops the Authorization header when a download redirects to another host
        self._http = httpx.Client(
            base_url=API, timeout=300, follow_redirects=True, transport=transport,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubArtifacts:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, url: str, **kw) -> httpx.Response:
        for attempt in range(1, self._tries + 1):
            try:
                r = self._http.request(method, url, **kw)
            except httpx.TransportError:
                if attempt == self._tries:
                    raise
                self._sleep(2 ** attempt)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < self._tries:
                self._sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"GitHub {method} {url}: HTTP {r.status_code} {r.text[:200]}")
            return r
        raise AssertionError("unreachable")

    def list_snapshots(self) -> list[Artifact]:
        out, page = [], 1
        while True:
            r = self._request("GET", f"/repos/{self._repo}/actions/artifacts",
                              params={"per_page": 100, "page": page})
            batch = r.json().get("artifacts", [])
            out += [Artifact(a["id"], a["name"][len(PREFIX):], a.get("expired", False))
                    for a in batch if a["name"].startswith(PREFIX)]
            if len(batch) < 100:
                return sorted(out, key=lambda a: a.snapshot)
            page += 1

    def download(self, artifact_id: int) -> bytes:
        return self._request("GET", f"/repos/{self._repo}/actions/artifacts/{artifact_id}/zip").content

    def delete(self, artifact_id: int) -> None:
        self._request("DELETE", f"/repos/{self._repo}/actions/artifacts/{artifact_id}")


def unpack(zip_bytes: bytes, final: Path) -> None:
    """Extract an artifact into `final`, atomically: a half-written folder never looks complete."""
    tmp = final.with_name(final.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for member in z.infolist():
            name = Path(member.filename).name  # flat folder; ignore any paths inside the zip
            if name and not member.is_dir():
                (tmp / name).write_bytes(z.read(member))
    if not (tmp / "manifest.json").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"Artifact for {final.name} has no manifest.json")
    tmp.rename(final)


@dataclass
class SyncResult:
    downloaded: list[str]
    already_had: list[str]
    failed: list[str]


def sync(gh: GitHubArtifacts, settings: Settings, *, log=print) -> SyncResult:
    result = SyncResult([], [], [])
    for a in gh.list_snapshots():
        if a.expired:
            continue
        final = settings.raw_dir(a.snapshot)
        try:
            if (final / "manifest.json").exists():
                result.already_had.append(a.snapshot)
            else:
                unpack(gh.download(a.id), final)
                result.downloaded.append(a.snapshot)
            gh.delete(a.id)
        except Exception as e:  # keep the artifact; try again next time
            result.failed.append(a.snapshot)
            log(f"  {a.snapshot}: {e}")
    log(f"Sync: {len(result.downloaded)} downloaded, {len(result.already_had)} already on disk, "
        f"{len(result.failed)} failed" + (f" ({', '.join(result.downloaded)})" if result.downloaded else ""))
    return result
