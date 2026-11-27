from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def pending(demo):
    client, headers = demo
    response = client.post("/shipments/scan-delays", params={"limit": 3}, headers=headers)
    assert response.status_code == 200
    late_id, _ = response.json()["created_exception_ids"]
    return f"/exceptions/{late_id}"


@pytest.mark.parametrize(("action", "status", "opposite"), [
    ("approve", "APPROVED", "reject"),
    ("reject", "REJECTED", "approve"),
])
def test_review_survives_restart_and_replay(demo, pending, monkeypatch, action, status, opposite):
    client, headers = demo
    initial = client.get(pending).json()
    operational = {p: client.get(p).json() for p in ("/shipments", "/carriers", "/warehouses")}
    decided_at = client.app.state.clock() + timedelta(minutes=7)
    client.app.state.clock = lambda: decided_at
    response = client.post(f"{pending}/{action}", headers=headers, json={"reviewed_by": "spoofed"})
    assert response.status_code == 200
    reviewed = response.json()
    assert reviewed == initial | {
        "status": status, "reviewed_by": "dispatcher", "reviewed_at": "2026-01-10T12:07:00Z",
    }
    assert {p: client.get(p).json() for p in operational} == operational

    monkeypatch.setenv("REVIEWER_ID", "next-dispatcher")
    with TestClient(create_app()) as restarted:
        assert restarted.get(pending).json() == reviewed
        assert restarted.get(f"/exceptions?status={status}").json() == [reviewed]
        remaining, = restarted.get("/exceptions?status=PENDING_REVIEW").json()
        assert remaining["shipment_id"] == "DEMO-STALE"
        patch = restarted.patch("/shipments/DEMO-LATE", headers=headers, json={
            "expected_revision": 1, "status": "AT_HUB",
        })
        assert patch.status_code == 200
        replay = restarted.post(f"{pending}/{action}", headers=headers)
        assert replay.status_code == 200
        assert replay.json() == reviewed
        assert restarted.post(f"{pending}/{opposite}", headers=headers).status_code == 409
        assert restarted.get(pending).json() == reviewed


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_review_auth_missing_and_stale_pending(demo, pending, action):
    client, headers = demo
    initial = client.get(pending).json()
    for auth in ({}, {"X-API-Key": "invalid"}):
        assert client.post(f"{pending}/{action}", headers=auth).status_code == 401
    assert client.post(f"/exceptions/missing/{action}", headers=headers).status_code == 404
    patch = client.patch("/shipments/DEMO-LATE", headers=headers, json={
        "expected_revision": initial["shipment_revision"], "status": "DELIVERED",
    })
    assert patch.status_code == 200
    assert client.post(f"{pending}/{action}", headers=headers).status_code == 409
    assert client.get(pending).json() == initial


@pytest.mark.portability
def test_approve_races_reject(demo, pending):
    client, headers = demo
    start = Barrier(2, timeout=5)

    def decide(action):
        start.wait()
        return client.post(f"{pending}/{action}", headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        approve, reject = pool.map(decide, ("approve", "reject"))
    assert sorted([approve.status_code, reject.status_code]) == [200, 409]
    winner, status = (approve, "APPROVED") if approve.status_code == 200 else (reject, "REJECTED")
    assert winner.json()["status"] == status
    assert client.get(pending).json() == winner.json()
