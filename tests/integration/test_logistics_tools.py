from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent.recommendations import validate_recommendation
from app.agent.tools import LogisticsTools
from app.cli import seed_demo
from app.models import Base, Carrier, Shipment, Warehouse

OBSERVED = datetime(2026, 5, 1, 12, tzinfo=UTC)


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    seed_demo(engine, clock=lambda: OBSERVED)
    try:
        yield engine
    finally:
        engine.dispose()


def tools_for(engine, shipment_id="DEMO-LATE"):
    with Session(engine) as session:
        return LogisticsTools(engine, session.get(Shipment, shipment_id), OBSERVED)


def test_demo_registry_supplies_validator_evidence(engine):
    tools = tools_for(engine)
    assert {tool["name"] for tool in tools.definitions()} == {
        "get_shipment_status",
        "estimate_delay",
        "find_alternate_carrier",
        "find_available_warehouse",
    }
    status = tools.call("get_shipment_status", {"shipment_id": "DEMO-LATE"})
    assert (status["revision"], status["carrier_id"], status["warehouse_id"]) == (
        1,
        "DEMO-ROAD",
        "DEMO-DEL-FULL",
    )
    assert tools.call("estimate_delay", {}) == {
        "minutes_past_sla": 2940,
        "tracking_age_minutes": 120,
    }
    assert tools.call("find_alternate_carrier", {}) == [
        {"id": "DEMO-EXPRESS", "avg_transit_days": 1, "reliability_score": 0.98}
    ]
    assert tools.call("find_available_warehouse", {}) == [
        {"id": "DEMO-DEL-EAST", "remaining_capacity": 12}
    ]
    for action, target in [
        ("REROUTE", {"alternate_carrier_id": "DEMO-EXPRESS"}),
        ("REASSIGN_WAREHOUSE", {"alternate_warehouse_id": "DEMO-DEL-EAST"}),
    ]:
        proposal = dict(
            action=action, reason="Eligible alternative", confidence=0.9, **target
        )
        assert validate_recommendation(proposal, tools.candidates).action == action


def test_carriers_filter_before_ranking_and_limiting(engine):
    with Session(engine) as session:
        # Make the assigned carrier otherwise eligible.
        session.get(Carrier, "DEMO-ROAD").avg_transit_days = 1
        for key, origin, destination, mode, days, score in [
            ("A-TIE", "BLR", "DEL", "road", 2, 0.98),
            ("Z-BEST", "BLR", "DEL", "road", 2, 1),
            ("REVERSED", "DEL", "BLR", "road", 1, 1),
            ("AIR", "BLR", "DEL", "air", 1, 1),
            ("SLOW", "BLR", "DEL", "road", 2.1, 1),
        ]:
            session.add(
                Carrier(
                    id=key,
                    name=key,
                    modes=[mode],
                    avg_transit_days=days,
                    lanes=[{"origin": origin, "destination": destination}],
                    reliability_score=score,
                )
            )
        session.commit()
    tools = tools_for(engine)
    assert [
        row["id"] for row in tools.call("find_alternate_carrier", {"max_days": 99})
    ] == ["Z-BEST", "A-TIE", "DEMO-EXPRESS"]
    assert tools.call("find_alternate_carrier", {"max_days": -1}) == []
    assert tools.candidates.carrier_ids == ()


def test_warehouse_exclusions_and_unassigned_shipment(engine):
    with Session(engine) as session:
        session.add(Warehouse(id="BLR", location="BLR", capacity=5))
        session.commit()
    assert tools_for(engine, "DEMO-HEALTHY").call("find_available_warehouse", {}) == []
    stale = tools_for(engine, "DEMO-STALE")
    assert stale.call("find_available_warehouse", {})[0]["id"] == "DEMO-DEL-EAST"
    assert stale.call("estimate_delay", {}) == {
        "minutes_past_sla": 0,
        "tracking_age_minutes": 1800,
    }


def test_scope_and_argument_validation(engine):
    tools = tools_for(engine)
    for tool in tools.definitions():
        with pytest.raises(ValueError, match="outside the scan context"):
            tools.call(tool["name"], {"shipment_id": "DEMO-HEALTHY"})
    with pytest.raises(ValidationError):
        tools.call("find_alternate_carrier", {"destination": "BOM"})
    with pytest.raises(ValidationError):
        tools.call("find_alternate_carrier", {"max_days": True})
    with pytest.raises(ValueError, match="Unknown logistics tool"):
        tools.call("patch_shipment", {})
