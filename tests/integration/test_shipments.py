from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from alembic import command
from app.agent.recommendations import ObservedCandidates, validate_recommendation
from app.cli import seed_demo
from app.database import ALEMBIC_INI
from app.main import create_app
from app.models import Shipment, ShipmentException
from app.services.delays import classify_page

NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)
PATH = "/shipments/DEMO-LATE"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    key = token_urlsafe()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path.as_posix()}/demo.db")
    monkeypatch.setenv("REVIEWER_API_KEY", key)
    monkeypatch.setenv("REVIEWER_ID", "dispatcher")
    command.upgrade(Config(ALEMBIC_INI), "head")
    with TestClient(create_app()) as client:
        seed_demo(client.app.state.engine, lambda: NOW)
        yield client, {"X-API-Key": key}


def test_classify_seeded_page(demo):
    client, _ = demo
    with Session(client.app.state.engine) as session:
        shipments = session.scalars(select(Shipment)).all()
    assert classify_page(shipments, observed_at=NOW) == {
        "DEMO-LATE": ("ETA_BREACH",),
        "DEMO-STALE": ("STALE_TRACKING",),
        "DEMO-HEALTHY": (),
    }


def test_revalidate_persisted_recommendation(demo):
    client, _ = demo
    engine = client.app.state.engine
    candidates = ObservedCandidates(carrier_ids=("DEMO-EXPRESS",))
    proposal = validate_recommendation(
        {"action": "REROUTE", "alternate_carrier_id": "DEMO-EXPRESS",
         "reason": "Express serves the delayed BLR–DEL lane.", "confidence": 0.8},
        candidates,
    )
    with Session(engine) as session, session.begin():
        row = ShipmentException(
            shipment_id="DEMO-LATE", shipment_revision=1, reasons=("ETA_BREACH",),
            observed_at=NOW, created_at=NOW, recommendation=proposal.model_dump(mode="json"),
            evidence={"candidates": candidates.model_dump(mode="json")},
            provider="fake", model="demo", source="fake", fallback_code=None,
        )
        session.add(row)
        session.flush()
        exception_id = row.id

    with Session(engine) as session:
        stored = session.get(ShipmentException, exception_id)
        observed = ObservedCandidates.model_validate(stored.evidence["candidates"])
        assert validate_recommendation(stored.recommendation, observed) == proposal
        assert (stored.source, stored.fallback_code) == ("fake", None)


def test_seed_repair_preserves_tracking_and_review(demo):
    client, headers = demo
    paths = ("/carriers", "/warehouses", "/shipments")
    before = [client.get(path).json() for path in paths]
    assert [len(rows) for rows in before] == [2, 2, 3]
    by_id = {row["id"]: row for row in before[2]}
    assert by_id["DEMO-LATE"]["sla_deadline"] < by_id["DEMO-LATE"]["eta"]
    assert by_id["DEMO-STALE"]["last_tracking_update"] == "2026-01-09T06:00:00Z"
    assert by_id["DEMO-HEALTHY"]["last_tracking_update"] == "2026-01-10T11:00:00Z"

    engine = client.app.state.engine
    seed_demo(engine, lambda: NOW + timedelta(days=1))
    assert [client.get(path).json() for path in paths] == before

    patch = {"expected_revision": 1, "eta": "2026-01-13T15:30:00+05:30"}
    result = client.patch(PATH, json=patch, headers=headers).json()
    assert (result["eta"], result["revision"]) == ("2026-01-13T10:00:00Z", 2)
    assert client.patch(PATH, json=patch, headers=headers).status_code == 409
    patch["expected_revision"] = 2
    assert client.patch(PATH, json=patch, headers=headers).json() == result

    with Session(engine) as session, session.begin():
        session.delete(session.get(Shipment, "DEMO-STALE"))
        session.add(ShipmentException(
            id="review", shipment_id="DEMO-LATE", shipment_revision=1, reasons=("ETA_BREACH",),
            observed_at=NOW, recommendation={}, evidence={}, provider="fake", model="demo",
            source="fake", created_at=NOW, status="APPROVED", reviewed_at=NOW, reviewed_by="tester",
        ))
    seed_demo(engine, lambda: NOW + timedelta(days=2))
    with TestClient(create_app()) as restarted:
        assert restarted.get(PATH).json() == result
        assert restarted.get("/shipments/DEMO-STALE").status_code == 200
        with Session(restarted.app.state.engine) as session:
            review = session.get(ShipmentException, "review")
            assert (review.status, review.reviewed_by, review.reviewed_at) == ("APPROVED", "tester", NOW)


def test_create_and_patch_validation(demo):
    client, headers = demo
    data = client.get(PATH).json()
    data.pop("revision")
    data.update(id="S1", eta="2026-01-12T17:30:00+05:30")
    item = "/shipments/S1"
    assert client.post("/shipments", json=data).status_code == 401
    for change in ({"eta": "2026-01-10T12:00:00"}, {"carrier_id": "missing"}, {"warehouse_id": "missing"}):
        assert client.post("/shipments", json=data | change, headers=headers).status_code == 422
        assert client.get(item).status_code == 404
    created = client.post("/shipments", json=data, headers=headers)
    assert created.status_code == 201
    assert created.json()["eta"] == "2026-01-12T12:00:00Z"
    assert client.post("/shipments", json=data, headers=headers).status_code == 409
    patch = {"expected_revision": 1, "warehouse_id": None}
    assert client.patch(item, json=patch).status_code == 401
    for change in ({"eta": None}, {"last_tracking_update": "2026-01-10T12:00:00"}, {"carrier_id": "missing"}):
        assert client.patch(item, json=patch | change, headers=headers).status_code == 422
        assert client.get(item).json() == created.json()
    assert client.patch("/shipments/missing", json=patch, headers=headers).status_code == 404
    updated = client.patch(item, json=patch, headers=headers).json()
    assert (updated["warehouse_id"], updated["revision"]) == (None, 2)


def test_concurrent_updates_have_one_winner(demo):
    client, headers = demo

    def change(status):
        return client.patch(PATH, json={"expected_revision": 1, "status": status}, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(change, ["AT_HUB", "DELIVERED"]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json() for response in responses if response.status_code == 200)
    assert client.get(PATH).json() == winner
    assert winner["revision"] == 2
