import argparse
import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from dotenv import dotenv_values, set_key
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import DOTENV_PATH, load_settings
from app.database import create_database_engine, dialect_insert
from app.demo import walkthrough
from app.models import Base, Carrier, Shipment, Warehouse
from app.services.delays import utc_now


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
    shipments: list[dict[str, Any]] = [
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
    with engine.begin() as connection:
        for table, rows in ((Carrier, carriers), (Warehouse, warehouses), (Shipment, shipments)):
            statement = dialect_insert(engine, table).on_conflict_do_nothing(index_elements=["id"])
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


def init_demo_settings() -> None:
    template = DOTENV_PATH.with_name(".env.example")
    if not DOTENV_PATH.exists():
        DOTENV_PATH.write_bytes(template.read_bytes())
    existing = dotenv_values(DOTENV_PATH)
    names = {name.upper(): name for name in existing}
    for setting, value in dotenv_values(template).items():
        key = names.get(setting, setting)
        if setting == "REVIEWER_API_KEY" and not (existing.get(key) or "").strip():
            set_key(DOTENV_PATH, key, secrets.token_urlsafe(32))
        elif setting == "REVIEWER_ID" and not (existing.get(key) or "").strip():
            set_key(DOTENV_PATH, key, "demo-dispatcher")
        elif key not in existing:
            set_key(DOTENV_PATH, key, value or "")


def main() -> None:
    parser = argparse.ArgumentParser(description="Shipment Exception Agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed-demo")
    commands.add_parser("smoke-provider")
    commands.add_parser("init-demo-settings")
    demo = commands.add_parser("demo", help="Walk through the local dispatcher review")
    demo.add_argument("--approve", action="store_true",
                      help="Approve the pending DEMO-LATE proposal without prompting")
    args = parser.parse_args()
    if args.command == "demo":
        walkthrough(args.approve)
        return
    if args.command == "init-demo-settings":
        init_demo_settings()
        return
    if args.command == "smoke-provider":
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
