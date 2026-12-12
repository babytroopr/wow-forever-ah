"""Collection tests on small fake data. No real API calls: a fake Blizzard server built on httpx.MockTransport."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from wowah import fetch
from wowah.client import BlizzardClient
from wowah.config import Settings

HOST = "https://eu.api.blizzard.com"
LM = "Sat, 12 Dec 2026 07:37:04 GMT"
FACTION = {110: "Alliance", 113: "Horde", 116: "Blackwater", 112: "Alliance"}

HOUSE_AUCTIONS = [
    {"id": 1, "item": {"id": 19019}, "quantity": 1, "buyout": 1_000_000, "time_left": "LONG"},
    {"id": 2, "item": {"id": 19019, "bonus_lists": [1, 2], "context": 3, "modifiers": [{"type": 9, "value": 60}]},
     "quantity": 1, "buyout": 2_000_000, "time_left": "SHORT"},
    {"id": 3, "item": {"id": 19019}, "quantity": 1, "bid": 900_000, "time_left": "SHORT"},  # bid only
    {"id": 4, "item": {"id": 82800, "pet_species_id": 39}, "quantity": 1, "buyout": 20_000, "time_left": "LONG"},
    {"id": 5, "item": {"id": 82800, "pet_species_id": 40}, "quantity": 1, "buyout": 50_000, "time_left": "LONG"},
    {"id": 6, "item": {"id": 7000}, "quantity": 4, "buyout": 1_001, "time_left": "LONG"},  # 250.25 per unit
]
COMMODITIES = [
    {"id": 10, "item": {"id": 2589}, "quantity": 20, "unit_price": 100, "time_left": "SHORT"},
    {"id": 11, "item": {"id": 2589}, "quantity": 1, "unit_price": 5000, "time_left": "SHORT"},
]


def fake_blizzard(calls: list[str] | None = None, *, fail_first_429: bool = False):
    hits: dict[str, int] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if calls is not None:
            calls.append(path)
        hits[path] = hits.get(path, 0) + 1
        if req.url.host == "oauth.battle.net":
            return httpx.Response(200, json={"access_token": "t"})
        headers = {"last-modified": LM}
        if path == "/data/wow/ruleset/1/auctions/":
            return httpx.Response(200, headers=headers, json={
                "_links": {"self": {"href": f"{HOST}/data/wow/ruleset/1/auctions/?namespace=x"}},
                "auctions": [{"key": {"href": f"{HOST}/data/wow/ruleset/1/auctions/{i}?namespace=x"},
                              "name": f"{f} Auction House", "id": i} for i, f in FACTION.items()]})
        if path.endswith("/commodities"):
            hid = int(path.split("/")[-2])
            return httpx.Response(200, headers=headers, json={} if hid == 112 else {"auctions": COMMODITIES})
        if path.startswith("/data/wow/ruleset/1/auctions/"):
            hid = int(path.rsplit("/", 1)[1])
            if fail_first_429 and hid == 113 and hits[path] == 1:
                return httpx.Response(429)
            return httpx.Response(200, headers=headers, json={"id": hid} if hid == 112 else {"auctions": HOUSE_AUCTIONS})
        if path.startswith("/data/wow/item/"):
            item_id = int(path.rsplit("/", 1)[1])
            ns = req.url.params["namespace"]
            if item_id == 503:
                return httpx.Response(503)
            if item_id == 2589 and ns == "static-forever-eu":
                return httpx.Response(200, json={"name": "Linen Cloth"})
            if item_id == 19019 and ns == "static-classic1x-eu":
                return httpx.Response(200, json={"name": "Thunderfury"})
            return httpx.Response(404)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def make_client(transport) -> BlizzardClient:
    return BlizzardClient("id", "secret", HOST, "en_GB", transport=transport, sleep=lambda s: None)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(client_id="id", client_secret="secret", data_dir=tmp_path / "data")

def test_faction_from_name():
    assert fetch.faction_from_name("Horde Auction House") == "Horde"
    assert fetch.faction_from_name(None) == "Unknown"

def test_commodities_href():
    assert fetch.commodities_href(f"{HOST}/data/wow/ruleset/1/auctions/110?namespace=x") == \
        f"{HOST}/data/wow/ruleset/1/auctions/110/commodities?namespace=x"

def test_fetch_writes_snapshot_and_skips_duplicates(settings):
    calls: list[str] = []
    with make_client(fake_blizzard(calls, fail_first_429=True)) as c:
        first = fetch.fetch_snapshot(c, settings, log=lambda *a: None)
        n_calls = len(calls)
        second = fetch.fetch_snapshot(c, settings, log=lambda *a: None)
    assert first.new and first.snapshot == "20261212T073704Z"
    assert not second.new
    assert len(calls) == n_calls + 1  # second run only read the index
    manifest = json.loads((first.path / "manifest.json").read_text())
    assert [h["faction"] for h in manifest["houses"]] == ["Alliance", "Alliance", "Horde", "Blackwater"]
    assert all(h["auctions"]["status"] == 200 for h in manifest["houses"])  # the 429 was retried
    assert not (first.path.parent / (first.path.name + ".partial")).exists()

def test_client_refreshes_expired_token():
    tokens = iter(["old", "new"])
    def handler(req):
        if req.url.host == "oauth.battle.net":
            return httpx.Response(200, json={"access_token": next(tokens)})
        ok = req.headers["authorization"] == "Bearer new"
        return httpx.Response(200 if ok else 401, json={})
    with make_client(httpx.MockTransport(handler)) as c:
        assert c.get("/x", "ns").status == 200

def test_peek_reads_only_the_index(settings):
    calls: list[str] = []
    with make_client(fake_blizzard(calls)) as c:
        assert fetch.peek_snapshot(c, settings) == "20261212T073704Z"
    assert [p for p in calls if p != "/token"] == ["/data/wow/ruleset/1/auctions/"]
    assert settings.snapshots() == []  # nothing written
