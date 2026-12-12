"""sync: GitHub artifacts -> raw folders. No real network."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from wowah import sync
from wowah.config import Settings


def artifact_zip(snapshot: str, with_manifest: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if with_manifest:
            z.writestr("manifest.json", json.dumps({"snapshot": snapshot}))
        z.writestr("index.json.gz", b"x")
    return buf.getvalue()


class FakeGitHub:
    """Minimal artifacts API: list, download (via redirect, like GitHub), delete."""

    def __init__(self, artifacts: dict[int, tuple[str, bytes]], fail_download: set[int] = frozenset()):
        self.artifacts = dict(artifacts)
        self.fail_download = fail_download
        self.deleted: list[int] = []
        self.auth_on_blob: list[str | None] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.url.host == "blob.example":
            self.auth_on_blob.append(req.headers.get("authorization"))
            return httpx.Response(200, content=self.artifacts[int(path.strip("/"))][1])
        if req.method == "GET" and path == "/repos/me/repo/actions/artifacts":
            arts = [{"id": i, "name": n, "expired": False} for i, (n, _) in self.artifacts.items()]
            arts.append({"id": 999, "name": "something-else", "expired": False})
            return httpx.Response(200, json={"artifacts": arts})
        if req.method == "GET" and path.endswith("/zip"):
            aid = int(path.split("/")[-2])
            if aid in self.fail_download:
                return httpx.Response(404, json={"message": "gone"})
            return httpx.Response(302, headers={"location": f"https://blob.example/{aid}"})
        if req.method == "DELETE":
            self.deleted.append(int(path.rsplit("/", 1)[1]))
            return httpx.Response(204)
        return httpx.Response(404)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(client_id="id", client_secret="secret", data_dir=tmp_path / "data", github_repo="me/repo", github_token="tok")


def run_sync(settings, fake: FakeGitHub) -> sync.SyncResult:
    with sync.GitHubArtifacts("me/repo", "tok", transport=httpx.MockTransport(fake.handler),
                              sleep=lambda s: None) as gh:
        return sync.sync(gh, settings, log=lambda *a: None)


def test_sync_downloads_skips_and_deletes(settings):
    have = settings.raw_dir("20261212T013704Z")
    have.mkdir(parents=True)
    (have / "manifest.json").write_text("{}")
    fake = FakeGitHub({
        1: ("snapshot-20261212T003704Z", artifact_zip("20261212T003704Z")),
        2: ("snapshot-20261212T013704Z", artifact_zip("20261212T013704Z")),
    })
    result = run_sync(settings, fake)
    assert result.downloaded == ["20261212T003704Z"]
    assert result.already_had == ["20261212T013704Z"]
    assert sorted(fake.deleted) == [1, 2]  # both are safely on disk now
    assert (settings.raw_dir("20261212T003704Z") / "index.json.gz").read_bytes() == b"x"
    assert settings.snapshots() == ["20261212T003704Z", "20261212T013704Z"]
    assert fake.auth_on_blob == [None]  # token not sent to the download host
    assert run_sync(settings, FakeGitHub({})).downloaded == []


def test_sync_keeps_artifact_when_download_fails(settings):
    fake = FakeGitHub({1: ("snapshot-A", artifact_zip("A")), 2: ("snapshot-B", artifact_zip("B", with_manifest=False))},
                      fail_download={1})
    result = run_sync(settings, fake)
    assert sorted(result.failed) == ["A", "B"]  # 404 on download; zip without manifest
    assert fake.deleted == []
    assert settings.snapshots() == []
    assert not any(settings.data_dir.joinpath("raw").glob("*.partial"))
