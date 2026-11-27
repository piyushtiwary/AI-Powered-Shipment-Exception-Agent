import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from app.config import load_settings
from app.database import create_database_engine
from app.models import Base, Carrier, Shipment, Warehouse


def utc_now() -> datetime:
    return datetime.now(UTC)


def seed_demo(engine: Engine, clock: Callable[[], datetime] = utc_now) -> None:
    now = clock()
    if now.utcoffset() is None:
        raise ValueError("Demo clock requires a UTC offset")
    now = now.astimezone(UTC)
    lane = {"origin": "BLR", "destination": "DEL"}
    carriers = [
        dict(id="DEMO-ROAD", name="Demo Road Freight", modes=["road"], lanes=[lane],
             avg_transit_days=3, reliability_score=0.80),
        dict(id="DEMO-EXPRESS", name="Demo Express", modes=["road"], lanes=[lane],
             avg_transit_days=1, reliability_score=0.98),
    ]
    warehouses = [
        dict(id="DEMO-DEL-FULL", location="DEL", capacity=20, current_load=20),
        dict(id="DEMO-DEL-EAST", location="DEL", capacity=20, current_load=8),
    ]
    common = dict(**lane, mode="road", status="IN_TRANSIT", carrier_id="DEMO-ROAD")
    shipments = [
        dict(**common, id="DEMO-LATE", warehouse_id="DEMO-DEL-FULL",
             eta=now + timedelta(days=2), sla_deadline=now - timedelta(hours=1),
             last_tracking_update=now - timedelta(hours=2)),
        dict(**common, id="DEMO-STALE", warehouse_id=None,
             eta=now + timedelta(days=1), sla_deadline=now + timedelta(days=2),
             last_tracking_update=now - timedelta(hours=30)),
        dict(**common, id="DEMO-HEALTHY", warehouse_id="DEMO-DEL-EAST",
             eta=now + timedelta(days=1), sla_deadline=now + timedelta(days=2),
             last_tracking_update=now - timedelta(hours=1)),
    ]
    insert = {"sqlite": sqlite_insert, "postgresql": postgres_insert}[engine.dialect.name]
    with engine.begin() as connection:
        for table, rows in ((Carrier, carriers), (Warehouse, warehouses), (Shipment, shipments)):
            statement = insert(table).on_conflict_do_nothing(index_elements=["id"])
            connection.execute(statement, rows)


def smoke_provider() -> None:
    """Exercise the configured live provider using only the in-memory demo fixture."""
    from app.agent.loop import provider_for, run_agent
    from app.agent.providers import AssistantReply, ToolResult
    from app.agent.recommendations import ReassignWarehouse, Reroute

    settings = load_settings()
    if settings.llm_provider == "fake":
        raise SystemExit("Select deepseek or openai for the live smoke run.")
    engine = create_engine("sqlite://")
    try:
        now = utc_now()
        Base.metadata.create_all(engine)
        seed_demo(engine, clock=lambda: now)
        with Session(engine) as session:
            late = session.get_one(Shipment, "DEMO-LATE")
            session.expunge(late)
        result = run_agent(engine, late, now, provider_for(settings))
    finally:
        engine.dispose()
    proposal = result.recommendation
    target = None
    if isinstance(proposal, Reroute):
        target = proposal.alternate_carrier_id
    elif isinstance(proposal, ReassignWarehouse):
        target = proposal.alternate_warehouse_id
    reads = [msg.name for msg in result.transcript if isinstance(msg, ToolResult)]
    usage = [msg.usage for msg in result.transcript if isinstance(msg, AssistantReply)]
    print(json.dumps({
        "provider": result.provider, "model": result.model, "tools": reads,
        "action": proposal.action, "validated_target": target, "usage_by_turn": usage,
        "fallback_code": result.fallback_code,
    }, indent=2))
    if not (target and reads and usage and all(usage)):
        raise SystemExit("The live run did not produce a complete target and usage trace.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Shipment Exception Agent")
    parser.add_argument("command", choices=["seed-demo", "smoke-provider"])
    if parser.parse_args().command == "smoke-provider":
        smoke_provider()
        return
    engine = create_database_engine(load_settings())
    try:
        seed_demo(engine)
    finally:
        engine.dispose()
    print("Demo catalog and shipments are ready.")


if __name__ == "__main__":
    main()
