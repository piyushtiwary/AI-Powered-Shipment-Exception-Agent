"""Score the production scan against action and target labels kept outside the prompt."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent.prompt import PROMPT_VERSION
from app.models import Base, Carrier, Shipment, ShipmentException, Warehouse
from app.services.scan import scan_page

SCENARIOS = Path(__file__).with_name("scenarios.yaml")
Action = Literal["REROUTE", "REASSIGN_WAREHOUSE", "NOTIFY_CUSTOMER", "NO_ACTION"]


class ShipmentFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = "BLR"
    destination: str = "DEL"
    mode: str = "road"
    status: str = "IN_TRANSIT"
    sla_in_min: int = 2880
    eta_slip_min: int
    tracking_age_min: int = Field(default=120, ge=0)
    carriers: tuple[str, ...] = ()
    warehouses: tuple[str, ...] = ()


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    description: str
    shipment: ShipmentFacts
    expected: dict[Action, list[str]]


class Suite(BaseModel):
    observed_at: datetime
    carriers: dict[str, dict]
    warehouses: dict[str, dict]
    cases: list[Case]


def load_suite():
    data = SCENARIOS.read_text(encoding="utf-8")
    return Suite.model_validate(yaml.safe_load(data)), sha256(data.encode()).hexdigest()


def seed_case(session, suite, case):
    facts = case.shipment
    lane = {"origin": facts.origin, "destination": facts.destination}
    session.add(Carrier(id="C0", name="Assigned", modes=[facts.mode], lanes=[lane],
                        avg_transit_days=3, reliability_score=0.9))
    session.add(Warehouse(id="W0", location=facts.destination, capacity=10, current_load=10))
    for key in facts.carriers:
        row = suite.carriers[key]
        session.add(Carrier(id=key, name=key, modes=[row["mode"]],
                            lanes=[{"origin": row["origin"], "destination": row["destination"]}],
                            avg_transit_days=row["days"], reliability_score=row["reliability"]))
    for key in facts.warehouses:
        session.add(Warehouse(id=key, **suite.warehouses[key]))
    session.flush()
    deadline = suite.observed_at + timedelta(minutes=facts.sla_in_min)
    session.add(Shipment(
        id="LOAD", **lane, carrier_id="C0", warehouse_id="W0", status=facts.status, mode=facts.mode,
        sla_deadline=deadline, eta=deadline + timedelta(minutes=facts.eta_slip_min),
        last_tracking_update=suite.observed_at - timedelta(minutes=facts.tracking_age_min),
    ))


class MeteredProvider:
    """Keep only model identifiers and numeric usage, including gaps for failed calls."""

    def __init__(self, provider):
        self.provider = provider
        self.source = provider.source
        self.model = provider.model
        self.turns = []
        self.reported_models = set()

    async def reply(self, messages, tools, *, timeout, max_retries):
        self.turns.append(None)
        reply = await self.provider.reply(messages, tools, timeout=timeout, max_retries=max_retries)
        self.turns[-1] = reply.usage
        if reply.reported_model:
            self.reported_models.add(reply.reported_model)
        return reply


def score(expected, action, target, fallback, calls):
    if not expected:
        return "healthy_skip" if action is None and calls == 0 else "unexpected_investigation"
    if fallback:
        return "fallback"
    if action is None:
        return "missed_flag"
    if action not in expected:
        return "wrong_action"
    targets = expected[action]
    if targets and target not in targets or not targets and target is not None:
        return "wrong_target"
    return "acceptable"


def evaluate_case(suite, case, provider):
    engine = create_engine("sqlite://")
    meter = MeteredProvider(provider)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session, session.begin():
            seed_case(session, suite, case)
        started = datetime.now(UTC)
        tick = perf_counter()
        page = scan_page(engine, meter, lambda: suite.observed_at, cursor=None, limit=1)
        elapsed_ms = round((perf_counter() - tick) * 1000)
        assert page.scanned == 1 and page.flagged == len(page.created_exception_ids)
        with Session(engine) as session:
            record = session.get_one(ShipmentException, page.created_exception_ids[0]) if page.flagged else None
            proposal = record.recommendation if record else {}
            action = proposal.get("action")
            target = proposal.get("alternate_carrier_id") or proposal.get("alternate_warehouse_id")
            fallback = record.fallback_code if record else None
            evidence = record.evidence if record else {}
            return {
                "id": case.id, "started_at": started.isoformat(), "provider": meter.source,
                "model": meter.model, "reported_models": sorted(meter.reported_models),
                "prompt_version": PROMPT_VERSION, "expected": case.expected,
                "flagged": bool(page.flagged), "action": action, "target": target, "fallback": fallback,
                "reasons": list(record.reasons) if record else [],
                "observed_candidates": evidence.get("candidates", {}),
                "tools": [r["name"] for r in evidence.get("tool_results", [])],
                "latency_ms": elapsed_ms, "usage_by_call": meter.turns,
                "outcome": score(case.expected, action, target, fallback, len(meter.turns)),
            }
    finally:
        engine.dispose()


def summarize(rows):
    flagged = [r for r in rows if r["expected"]]
    controls = [r for r in rows if not r["expected"]]
    latencies = sorted(r["latency_ms"] for r in flagged)
    turns = [t for r in rows for t in r["usage_by_call"]]
    tokens = Counter()
    for turn in turns:
        if turn is not None:
            tokens.update(turn)
    return {
        "cases_run": len(rows), "expected_flagged": len(flagged),
        "observed_flagged": sum(r["flagged"] for r in rows),
        "acceptable": sum(r["outcome"] == "acceptable" for r in flagged),
        "controls": len(controls), "healthy_skips": sum(r["outcome"] == "healthy_skip" for r in controls),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "fallbacks": dict(Counter(r["fallback"] for r in rows if r["fallback"])),
        "flagged_latency_ms": {
            "median": median(latencies), "p95": latencies[ceil(0.95 * len(latencies)) - 1],
        } if latencies else None,
        "provider_calls": len(turns), "calls_missing_usage": turns.count(None),
        "reported_tokens": dict(tokens),
    }
