"""Copy snapshots collected in the cloud to this PC.

Two places, both copied into <data>/raw/<id>/ (the same layout `fetch` writes):
- Google Drive (normal case): each cloud run uploads one raw snapshot folder to
  <drive_remote>/raw/<id>/, manifest.json last. `sync_drive` copies every complete folder that
  isn't on disk yet, using rclone. Drive keeps its copy as an off-site archive.
- GitHub artifacts (fallback, when a Drive upload failed): named "snapshot-<id>", kept 1 day.
  `sync` downloads and unpacks them, then deletes them on GitHub, but only once the snapshot is
  safely on disk (or was there already).

No Blizzard access and no parsing: this only moves files.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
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
    log(f"Artifact sync: {len(result.downloaded)} downloaded, {len(result.already_had)} already on disk, "
        f"{len(result.failed)} failed" + (f" ({', '.join(result.downloaded)})" if result.downloaded else ""))
    return result


# --- Google Drive (via rclone) ---

SNAPSHOT_RE = re.compile(r"^\d{8}T\d{6}Z$")


class DriveStore:
    """Snapshot folders on Google Drive, reached through the rclone program.

    The Drive key lives in rclone's config file; this class never reads it.
    """

    def __init__(self, remote: str, config: Path, exe: str = "rclone", *, run=subprocess.run):
        self._remote = remote.rstrip("/")
        self._base = [exe, "--config", str(config), "-q", "--retries", "5"]
        self._run = run

    def _rclone(self, *args: str) -> str:
        r = self._run([*self._base, *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"rclone {args[0]} failed: {(r.stderr or '').strip()[:300]}")
        return r.stdout

    def list_snapshots(self) -> list[str]:
        out = self._rclone("lsf", "--dirs-only", f"{self._remote}/raw")
        return sorted(n.strip().rstrip("/") for n in out.splitlines()
                      if SNAPSHOT_RE.match(n.strip().rstrip("/")))

    def download(self, snapshot: str, dest: Path) -> None:
        self._rclone("copy", f"{self._remote}/raw/{snapshot}", str(dest))


def sync_drive(drive: DriveStore, settings: Settings, *, log=print) -> SyncResult:
    result = SyncResult([], [], [])
    for snap in drive.list_snapshots():
        final = settings.raw_dir(snap)
        if (final / "manifest.json").exists():
            result.already_had.append(snap)
            continue
        tmp = final.with_name(final.name + ".partial")
        try:
            shutil.rmtree(tmp, ignore_errors=True)
            drive.download(snap, tmp)
            if not (tmp / "manifest.json").exists():  # upload still in progress; next time
                shutil.rmtree(tmp, ignore_errors=True)
                continue
            tmp.rename(final)
            result.downloaded.append(snap)
        except Exception as e:  # try again next time
            shutil.rmtree(tmp, ignore_errors=True)
            result.failed.append(snap)
            log(f"  {snap}: {e}")
    log(f"Drive sync: {len(result.downloaded)} downloaded, {len(result.already_had)} already on disk, "
        f"{len(result.failed)} failed" + (f" ({', '.join(result.downloaded)})" if result.downloaded else ""))
    return result
