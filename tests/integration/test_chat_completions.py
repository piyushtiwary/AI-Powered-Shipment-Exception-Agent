"""Run the SDK, tool registry and recommendation validator against fixture HTTP replies."""

import json
from datetime import UTC, datetime

import httpx2
import pytest
from openai import AsyncOpenAI
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent.loop import provider_for, run_agent
from app.agent.providers import AssistantReply
from app.agent.providers import chat_completions
from app.cli import seed_demo
from app.config import load_settings
from app.models import Base, Shipment


@pytest.fixture(params=["deepseek", "openai"])
def provider(request, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", request.param)
    monkeypatch.setenv("LLM_MODEL", "fixture-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.invalid")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "Authorization: Bearer unused-ambient-token")
    for name in ("openai", "deepseek"):
        monkeypatch.setenv(f"{name.upper()}_API_KEY", f"dummy-{name}")
    return provider_for(load_settings())


@pytest.fixture
def investigate(monkeypatch, provider):
    now = datetime(2026, 1, 10, tzinfo=UTC)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    seed_demo(engine, clock=lambda: now)

    def run(handler):
        def client(**options):
            assert 0 < options["timeout"] <= 10
            assert options["max_retries"] == 0
            return AsyncOpenAI(
                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
                **options,
            )

        monkeypatch.setattr(chat_completions, "AsyncOpenAI", client)
        with Session(engine) as session:
            late = session.get_one(Shipment, "DEMO-LATE")
            session.expunge(late)
        return run_agent(engine, late, now, provider)

    try:
        yield run
    finally:
        engine.dispose()


def function(call_id, name, arguments):
    return {"type": "function", "id": call_id, "function": {"name": name, "arguments": arguments}}


def completion(message, finish):
    return httpx2.Response(200, json={
        "object": "chat.completion", "id": "fixture", "created": 1, "model": "fixture-model",
        "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
    })


def test_seeded_chat_completions(provider, investigate):
    calls = [
        function("a", "get_shipment_status", "{}"),
        function("b", "find_alternate_carrier", '{"max_days": 1}'),
    ]
    requests = []

    def handle(request):
        requests.append(request)
        if len(requests) == 1:
            return completion({"content": "Checking options", "tool_calls": calls}, "tool_calls")
        return completion({"content": json.dumps({
            "action": "REROUTE", "confidence": 0.9, "reason": "Eligible alternate",
            "alternate_carrier_id": "DEMO-EXPRESS",
        })}, "stop")

    result = investigate(handle)
    assert result.source == provider.source
    assert result.recommendation.alternate_carrier_id == "DEMO-EXPRESS"
    assert result.candidates.carrier_ids == ("DEMO-EXPRESS",)
    assert len(requests) == 2
    for request in requests:
        base = "api.deepseek.com" if provider.source == "deepseek" else "api.openai.com/v1"
        assert str(request.url) == f"https://{base}/chat/completions"
        assert request.headers["Authorization"] == f"Bearer dummy-{provider.source}"
        body = json.loads(request.content)
        assert body["model"] == "fixture-model"
        assert all(tool["type"] == "function" for tool in body["tools"])
        schema = next(t["function"] for t in body["tools"] if t["function"]["name"] == "find_alternate_carrier")
        assert schema["parameters"]["properties"]["max_days"]["type"] == "integer"
        if provider.source == "deepseek":
            assert body["thinking"] == {"type": "disabled"}
        else:
            assert set(body) == {"messages", "model", "tools"}
    prompt, assistant, status, carriers = json.loads(requests[1].content)["messages"]
    assert prompt["role"] == "user"
    assert assistant == {"role": "assistant", "content": "Checking options", "tool_calls": calls}
    assert (status["role"], status["tool_call_id"], json.loads(status["content"])["id"]) == (
        "tool", "a", "DEMO-LATE"
    )
    assert carriers["tool_call_id"] == "b"
    assert json.loads(carriers["content"])[0]["id"] == "DEMO-EXPRESS"
    replies = [m for m in result.transcript if isinstance(m, AssistantReply)]
    assert [m.usage for m in replies] == [
        {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
    ] * 2


@pytest.mark.parametrize(("failure", "code"), [
    (401, "provider_error"), (429, "provider_error"), ("timeout", "timeout"),
    ("bad-json", "malformed_output"), ("bad-envelope", "malformed_output"),
    ("invalid-target", "invalid_target"),
])
def test_sdk_failures(investigate, failure, code):
    attempts = []

    def handle(request):
        attempts.append(request)
        if isinstance(failure, int):
            return httpx2.Response(failure, json={"error": {"message": "private detail"}})
        if failure == "timeout":
            raise httpx2.ReadTimeout("private detail", request=request)
        if failure == "bad-json":
            return completion({"tool_calls": [function("a", "estimate_delay", "{")]}, "tool_calls")
        if failure == "bad-envelope":
            return httpx2.Response(200, json={"choices": [{}]})
        return completion({"content": json.dumps({
            "action": "REROUTE", "reason": "Unsupported", "confidence": 1,
            "alternate_carrier_id": "DEMO-EXPRESS",
        })}, "stop")

    result = investigate(handle)
    assert len(attempts) == 1
    assert (result.source, result.fallback_code) == ("fallback", code)
    assert result.recommendation.action == "NO_ACTION"
    assert "private detail" not in result.recommendation.reason
