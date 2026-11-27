import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.agent import tools
from app.main import create_app
from app.services import scan

PATH = "/shipments/scan-delays"


def scan_page(demo, **params):
    client, headers = demo
    response = client.post(PATH, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_scan_all_pages_twice_and_reopen_queue(demo, monkeypatch):
    client, _ = demo
    provider = client.app.state.provider
    reply = AsyncMock(wraps=provider.reply)
    monkeypatch.setattr(provider, "reply", reply)

    def walk():
        pages = [scan_page(demo)]
        while cursor := pages[-1]["next_cursor"]:
            assert cursor not in [p["next_cursor"] for p in pages[:-1]]
            pages.append(scan_page(demo, cursor=cursor))
        return pages

    first = walk()
    assert [p["next_cursor"] for p in first] == ["DEMO-HEALTHY", "DEMO-LATE", None]
    assert [p["scanned"] for p in first] == [1, 1, 1]
    assert [p["flagged"] for p in first] == [0, 1, 1]
    assert all(p["observed_at"] == "2026-01-10T12:00:00Z" for p in first)
    ids = [item for p in first for item in p["created_exception_ids"]]
    assert len(set(ids)) == 2
    assert all(p["existing_exception_ids"] == [] for p in first)
    assert reply.await_count > 0
    reply.reset_mock()

    second = walk()
    assert [p["existing_exception_ids"] for p in second] == [p["created_exception_ids"] for p in first]
    assert all(p["created_exception_ids"] == [] for p in second)
    reply.assert_not_awaited()

    with TestClient(create_app()) as restarted:
        queue = restarted.get("/exceptions?status=PENDING_REVIEW").json()
        assert {row["id"] for row in queue} == set(ids)
        assert restarted.get("/exceptions?status=APPROVED").json() == []
        assert restarted.get("/exceptions/missing").status_code == 404
        row = restarted.get(f"/exceptions/{ids[0]}").json()
        assert row in queue
        assert row["status"] == "PENDING_REVIEW"
        assert row["reviewed_by"] is None and row["reviewed_at"] is None
        assert row["reasons"] == ["ETA_BREACH"]
        assert row["evidence"]["shipment"]["revision"] == row["shipment_revision"] == 1
        assert row["recommendation"]["alternate_carrier_id"] in row["evidence"]["candidates"]["carrier_ids"]
        assert (row["provider"], row["model"], row["source"]) == ("fake", "deterministic-demo", "fake")


def test_scan_auth_limits_and_cursor_boundaries(demo):
    client, headers = demo
    for auth in ({}, {"X-API-Key": "invalid"}):
        assert client.post(PATH, headers=auth, params={"limit": 3}).status_code == 401
    for params in ({"limit": 0}, {"limit": 4}, {"cursor": ""}):
        assert client.post(PATH, headers=headers, params=params).status_code == 422
    assert client.get("/exceptions").json() == []
    assert client.get("/exceptions?status=typo").status_code == 422
    empty = scan_page(demo, cursor="DEMO-STALE")
    assert empty["scanned"] == 0 and empty["next_cursor"] is None
    last_two = scan_page(demo, cursor="DEMO-I", limit=2)
    assert last_two["scanned"] == last_two["flagged"] == 2
    assert last_two["next_cursor"] is None


def test_reason_set_changes_with_time_on_same_revision(demo):
    client, _ = demo
    first = scan_page(demo, limit=3)
    later = client.app.state.clock() + timedelta(days=1)
    client.app.state.clock = lambda: later
    second = scan_page(demo, limit=3)
    assert (first["flagged"], second["flagged"]) == (2, 3)
    assert second["existing_exception_ids"] == first["created_exception_ids"][1:]
    rows = [client.get(f"/exceptions/{id}").json() for id in second["created_exception_ids"]]
    assert [(r["shipment_id"], r["shipment_revision"], r["reasons"]) for r in rows] == [
        ("DEMO-HEALTHY", 1, ["STALE_TRACKING"]),
        ("DEMO-LATE", 1, ["ETA_BREACH", "STALE_TRACKING"]),
    ]


@pytest.mark.portability
def test_overlapping_scans_return_one_winner(demo, monkeypatch):
    client, _ = demo
    provider = client.app.state.provider
    reply = provider.reply
    rendezvous = Barrier(2, timeout=5)

    async def overlap(messages, *args, **kwargs):
        if len(messages) == 1:
            rendezvous.wait()
        return await reply(messages, *args, **kwargs)

    monkeypatch.setattr(provider, "reply", overlap)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pages = list(pool.map(lambda _: scan_page(demo, cursor="DEMO-HEALTHY"), range(2)))
    created = [id for p in pages for id in p["created_exception_ids"]]
    existing = [id for p in pages for id in p["existing_exception_ids"]]
    row, = client.get("/exceptions").json()
    assert created == existing == [row["id"]]
    assert row["source"] == "fake"


def test_tracking_patch_during_recommendation(demo, monkeypatch):
    client, headers = demo
    provider = client.app.state.provider
    reply = provider.reply
    started, resume = Event(), Event()

    async def pause(*args, **kwargs):
        started.set()
        resume.wait(timeout=5)
        return await reply(*args, **kwargs)

    monkeypatch.setattr(provider, "reply", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(scan_page, demo, cursor="DEMO-HEALTHY")
        try:
            assert started.wait(timeout=5)
            patch = client.patch("/shipments/DEMO-LATE", headers=headers, json={
                "expected_revision": 1, "status": "AT_HUB",
            })
            assert patch.status_code == 200
        finally:
            resume.set()
        stale = pending.result()
    assert stale["skipped_stale_revisions"] == [{"shipment_id": "DEMO-LATE", "shipment_revision": 1}]
    assert stale["next_cursor"] == "DEMO-LATE"
    assert client.get("/exceptions").json() == []
    fresh = scan_page(demo, limit=2)
    row, = client.get("/exceptions").json()
    assert fresh["created_exception_ids"] == [row["id"]]
    assert row["shipment_revision"] == 2


def test_page_deadline_persists_timeout_and_resumes(demo, monkeypatch):
    client, _ = demo
    provider = client.app.state.provider
    timeouts = []

    async def slow(*args, timeout, **kwargs):
        timeouts.append(timeout)
        await asyncio.sleep(10)

    with monkeypatch.context() as patch:
        patch.setattr(scan, "PAGE_TIMEOUT", 0.25)
        patch.setattr(provider, "reply", slow)
        page = scan_page(demo, limit=3)
    assert len(timeouts) == 1 and 0 < timeouts[0] <= 0.25
    assert (page["scanned"], page["flagged"], page["next_cursor"]) == (2, 1, "DEMO-LATE")
    row, = client.get("/exceptions").json()
    assert (row["source"], row["fallback_code"], row["status"]) == ("fallback", "timeout", "PENDING_REVIEW")
    assert row["recommendation"]["action"] == "NO_ACTION"
    assert row["evidence"]["shipment"]["id"] == "DEMO-LATE"
    rest = scan_page(demo, cursor=page["next_cursor"], limit=3)
    assert rest["scanned"] == 1 and rest["next_cursor"] is None
    assert len(rest["created_exception_ids"]) == 1


def test_rescan_preserves_review_history(demo):
    client, headers = demo
    page = scan_page(demo, cursor="DEMO-HEALTHY")
    id, = page["created_exception_ids"]
    assert client.post(f"/exceptions/{id}/approve", headers=headers).status_code == 200
    assert scan_page(demo, cursor="DEMO-HEALTHY")["existing_exception_ids"] == [id]
    assert client.get("/exceptions?status=PENDING_REVIEW").json() == []
    reviewed, = client.get("/exceptions?status=APPROVED").json()
    assert (reviewed["id"], reviewed["reviewed_by"], reviewed["reviewed_at"]) == (
        id, "dispatcher", "2026-01-10T12:00:00Z",
    )


def test_tool_failure_leaves_evidence_and_finishes_page(demo, monkeypatch):
    client, _ = demo

    def unavailable(*args):
        raise RuntimeError("internal catalog error")

    monkeypatch.setattr(tools, "alternate_carriers", unavailable)
    page = scan_page(demo, limit=3)
    late, stale = [client.get(f"/exceptions/{id}").json() for id in page["created_exception_ids"]]
    assert late["status"] == "PENDING_REVIEW"
    assert (late["source"], late["fallback_code"]) == ("fallback", "tool_error")
    assert late["recommendation"]["confidence"] == 0
    assert late["evidence"]["tool_results"]
    assert stale["source"] == "fake"
