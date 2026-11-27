from datetime import UTC, datetime

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from alembic import command
from app.config import load_settings
from app.database import ALEMBIC_INI, create_database_engine
from app.main import create_app
from app.models import Carrier, Shipment, ShipmentException, Warehouse

OBSERVED = datetime.fromisoformat("2026-05-01T16:30:00+05:30")


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "data" / "shipments.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path.as_posix()}")
    return path


@pytest.fixture
def migrated(database):
    command.upgrade(Config(ALEMBIC_INI), "head")
    engine = create_database_engine(load_settings())
    try:
        yield engine
    finally:
        engine.dispose()


def carrier():
    return Carrier(
        id="C1",
        name="Parcel",
        modes=["road"],
        lanes=[{"origin": "BLR", "destination": "DEL"}],
        avg_transit_days=2,
        reliability_score=0.95,
    )


def shipment():
    return Shipment(
        id="S1",
        origin="BLR",
        destination="DEL",
        mode="road",
        carrier_id="C1",
        status="IN_TRANSIT",
        eta=OBSERVED,
        sla_deadline=OBSERVED,
        last_tracking_update=OBSERVED,
    )


def exception(reasons):
    return ShipmentException(
        shipment_id="S1",
        shipment_revision=1,
        reasons=reasons,
        observed_at=OBSERVED,
        created_at=OBSERVED,
        provider="fake",
        model="demo",
        source="fake",
        evidence={"carrier": "C1"},
        recommendation={"action": "NO_ACTION"},
    )


def test_readiness_tracks_migration_and_restart(database):
    cfg = Config(ALEMBIC_INI)
    with TestClient(create_app()) as client:
        assert not database.exists()
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503
        command.upgrade(cfg, "head")
        assert client.get("/ready").status_code == 200
    with TestClient(create_app()) as restarted:
        assert restarted.get("/ready").status_code == 200
        with restarted.app.state.engine.begin() as conn:
            assert set(inspect(conn).get_table_names()) == {
                "alembic_version",
                "carriers",
                "warehouses",
                "shipments",
                "shipment_exceptions",
            }
            conn.execute(text("UPDATE alembic_version SET version_num = 'unexpected'"))
        assert restarted.get("/ready").status_code == 503


def test_unreachable_database_preserves_liveness(database):
    database.parent.write_text("parent is a file", encoding="utf-8")
    with TestClient(create_app()) as client:
        assert client.get("/ready").status_code == 503
        assert client.get("/health").status_code == 200


def test_utc_round_trip_and_exception_uniqueness(migrated):
    with Session(migrated) as session, session.begin():
        session.add(carrier())
        session.flush()
        session.add(shipment())
        session.flush()
        record = exception(("STALE_TRACKING", "ETA_BREACH", "ETA_BREACH"))
        session.add(record)
        session.flush()
        exception_id = record.id

    with Session(migrated) as session:
        row = session.get(Shipment, "S1")
        assert row.eta == OBSERVED and row.eta.tzinfo is UTC
        assert row.revision == 1
        stored = session.get(ShipmentException, exception_id)
        assert stored.reasons == ("ETA_BREACH", "STALE_TRACKING")
        assert stored.status == "PENDING_REVIEW"
        assert stored.created_at.tzinfo is UTC
        assert stored.evidence == {"carrier": "C1"}
        session.add(exception(("ETA_BREACH", "STALE_TRACKING")))
        with pytest.raises(IntegrityError):
            session.flush()


def test_rejects_dangling_carrier_on_new_connection(migrated):
    # Hold one pooled connection so the write must open another.
    with migrated.connect() as first, Session(migrated) as session:
        assert first.scalar(text("PRAGMA foreign_keys")) == 1
        session.add(shipment())
        with pytest.raises(IntegrityError):
            session.flush()


def test_rejects_overloaded_warehouse(migrated):
    with Session(migrated) as session:
        session.add(Warehouse(id="W1", location="DEL", capacity=2, current_load=3))
        with pytest.raises(IntegrityError):
            session.flush()


def test_rejects_naive_timestamp(migrated):
    with Session(migrated) as session:
        row = shipment()
        row.eta = OBSERVED.replace(tzinfo=None)
        session.add(row)
        with pytest.raises(StatementError, match="requires a UTC offset"):
            session.flush()
