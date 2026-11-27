import asyncio
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent import loop
from app.agent.loop import provider_for, run_agent
from app.agent.providers import AssistantReply, ToolCall, ToolResult
from app.agent.tools import LogisticsTools
from app.cli import seed_demo
from app.config import load_settings
from app.models import Base, Carrier, Shipment, ShipmentException, Warehouse
from app.services.delays import classify_delay

NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)


class ScriptedFake:
    source = "fake"
    model = "scripted"

    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    async def reply(self, messages, tools, *, timeout, max_retries):
        assert 0 < timeout <= loop.REQUEST_TIMEOUT
        assert max_retries == 0
        self.requests.append((messages, tools))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def seeded():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    seed_demo(engine, clock=lambda: NOW)
    try:
        yield engine
    finally:
        engine.dispose()


def shipment(engine, key="DEMO-LATE"):
    with Session(engine) as session:
        return session.get(Shipment, key)


def test_scripted_transcript(seeded):
    batch = AssistantReply(
        content="Check tracking and available carriers.",
        tool_calls=(
            ToolCall("id-2", "get_shipment_status", {}),
            ToolCall("id-1", "find_alternate_carrier", {"max_days": 1}),
        ),
        usage={"total_tokens": 31},
    )
    final = AssistantReply(
        content=json.dumps(
            {
                "action": "REROUTE",
                "alternate_carrier_id": "DEMO-EXPRESS",
                "reason": "Eligible carrier",
                "confidence": 0.9,
            }
        )
    )
    provider = ScriptedFake(batch, final)
    result = run_agent(seeded, shipment(seeded), NOW, provider)
    first, second = provider.requests
    (prompt,) = first[0]
    assert first[1] == second[1]
    assert {definition["name"] for definition in first[1]} >= {
        call.name for call in batch.tool_calls
    }
    original, carriers = second[0][2:]
    assert second[0] == (prompt, batch, original, carriers)
    assert isinstance(original, ToolResult)
    assert (
        original.tool_call_id,
        original.name,
        json.loads(original.content)["id"],
    ) == (
        "id-2",
        "get_shipment_status",
        "DEMO-LATE",
    )
    assert (
        carriers.tool_call_id,
        carriers.name,
        json.loads(carriers.content)[0]["id"],
    ) == (
        "id-1",
        "find_alternate_carrier",
        "DEMO-EXPRESS",
    )
    assert result.transcript == (*second[0], final)
    assert result.source == "fake"


def test_seeded_scan_candidate_uses_configured_provider(seeded, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    provider = provider_for(load_settings())
    late = shipment(seeded)
    assert classify_delay(late, NOW) == ("ETA_BREACH",)
    result = run_agent(seeded, late, NOW, provider)
    assert result == run_agent(seeded, late, NOW, provider)
    assert (result.source, result.recommendation.action) == ("fake", "REROUTE")
    assert result.recommendation.alternate_carrier_id == "DEMO-EXPRESS"
    assert result.recommendation.alternate_carrier_id in result.candidates.carrier_ids


def test_demo_adjusts_to_available_evidence(seeded):
    provider = provider_for(load_settings())
    late = shipment(seeded)
    with Session(seeded) as session, session.begin():
        session.get(Carrier, "DEMO-EXPRESS").avg_transit_days = 3
    result = run_agent(seeded, late, NOW, provider)
    assert result.recommendation.action == "REASSIGN_WAREHOUSE"
    assert result.recommendation.alternate_warehouse_id == "DEMO-DEL-EAST"
    with Session(seeded) as session, session.begin():
        session.get(Warehouse, "DEMO-DEL-EAST").current_load = 20
    assert (
        run_agent(seeded, late, NOW, provider).recommendation.action
        == "NOTIFY_CUSTOMER"
    )
    stale = run_agent(seeded, shipment(seeded, "DEMO-STALE"), NOW, provider)
    assert (stale.source, stale.recommendation.action) == ("fake", "NOTIFY_CUSTOMER")


def test_tool_evidence_is_scoped_to_each_run(seeded):
    provider = ScriptedFake(
        AssistantReply(
            content=json.dumps(
                {
                    "action": "REROUTE",
                    "alternate_carrier_id": "DEMO-EXPRESS",
                    "reason": "Proposal",
                    "confidence": 1,
                }
            )
        )
    )
    result = run_agent(seeded, shipment(seeded), NOW, provider)
    assert_fallback(result, "invalid_target")


def assert_fallback(result, code):
    assert (result.source, result.fallback_code) == ("fallback", code)
    assert (result.recommendation.action, result.recommendation.confidence) == ("NO_ACTION", 0)
    assert "sensitive" not in result.recommendation.reason


def batch(*calls):
    return AssistantReply(tool_calls=calls)


@pytest.mark.parametrize(("reply", "code"), [
    (AssistantReply(), "malformed_output"),
    (AssistantReply(content="sensitive malformed JSON"), "malformed_output"),
    (AssistantReply(content='{"action":"MOVE"}'), "malformed_output"),
    (batch(ToolCall("1", "destroy_shipment", {})), "unknown_tool"),
    (batch(ToolCall("1", "estimate_delay", {"shipment_id": "OTHER"})), "outside_shipment_context"),
    (batch(ToolCall("1", "find_alternate_carrier", {"max_days": True})), "invalid_arguments"),
    (batch(ToolCall("read", "estimate_delay", {})), "malformed_output"),
    (TimeoutError("sensitive timeout details"), "timeout"),
    (RuntimeError("sensitive provider error"), "provider_error"),
])
def test_failure_after_read_is_persistable(seeded, monkeypatch, reply, code):
    def forbidden(*args, **kwargs):
        pytest.fail("Unlisted handler invoked")

    monkeypatch.setattr(LogisticsTools, "destroy_shipment", forbidden, raising=False)
    late = shipment(seeded)
    revision = late.revision
    provider = ScriptedFake(batch(ToolCall("read", "find_alternate_carrier", {})), reply)
    result = run_agent(seeded, late, NOW, provider)
    assert_fallback(result, code)
    assert len(provider.requests) == 2
    with Session(seeded) as session, session.begin():
        record = ShipmentException(
            shipment_id=late.id, shipment_revision=revision, reasons=classify_delay(late, NOW),
            observed_at=NOW, created_at=NOW, recommendation=result.recommendation.model_dump(),
            evidence=result.evidence, source=result.source, provider=result.provider,
            model=result.model, fallback_code=result.fallback_code,
        )
        session.add(record)
        session.flush()
        key = record.id
    with Session(seeded) as session:
        stored = session.get(ShipmentException, key)
        assert (stored.status, stored.fallback_code) == ("PENDING_REVIEW", code)
        assert stored.evidence["candidates"]["carrier_ids"] == ["DEMO-EXPRESS"]
        read, = stored.evidence["tool_results"]
        assert (read["id"], read["name"], read["result"][0]["id"]) == (
            "read", "find_alternate_carrier", "DEMO-EXPRESS"
        )
        assert session.get(Shipment, late.id).revision == revision


@pytest.mark.parametrize(("sizes", "code", "turns", "calls"), [
    ([1] * 6, "turn_limit", 5, 5),
    ([3, 6], "tool_limit", 2, 8),
])
def test_work_budgets(seeded, monkeypatch, sizes, code, turns, calls):
    dispatched = []
    original = LogisticsTools.call

    def count(self, name, arguments):
        dispatched.append(name)
        return original(self, name, arguments)

    monkeypatch.setattr(LogisticsTools, "call", count)
    provider = ScriptedFake(*[
        batch(*(ToolCall(f"{i}-{j}", "estimate_delay", {}) for j in range(size)))
        for i, size in enumerate(sizes)
    ])
    result = run_agent(seeded, shipment(seeded), NOW, provider)
    assert_fallback(result, code)
    assert (len(provider.requests), len(dispatched)) == (turns, calls)


def test_deadline_cancels_slow_provider(seeded, monkeypatch):
    monkeypatch.setattr(loop, "SHIPMENT_TIMEOUT", 0.25)

    class SlowProvider(ScriptedFake):
        cancelled = False

        async def reply(self, messages, tools, *, timeout, max_retries):
            self.requests.append(timeout)
            assert max_retries == 0
            if len(self.requests) == 1:
                await asyncio.sleep(0.04)
                return batch(ToolCall("read", "get_shipment_status", {}))
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    provider = SlowProvider()
    result = run_agent(seeded, shipment(seeded), NOW, provider)
    assert_fallback(result, "timeout")
    first, second = provider.requests
    assert 0 < second < first <= loop.SHIPMENT_TIMEOUT + 1e-8
    assert provider.cancelled
    assert result.evidence["tool_results"][0]["result"]["id"] == "DEMO-LATE"
