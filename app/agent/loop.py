import asyncio
import json
from dataclasses import dataclass
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import Engine

from app.agent.providers import AssistantReply, LLMClient, Message, Prompt, ToolCall, ToolResult
from app.agent.providers.fake import DemoProvider
from app.agent.recommendations import (
    NoAction,
    ObservedCandidates,
    Recommendation,
    UnobservedTarget,
    validate_recommendation,
)
from app.agent.tools import LogisticsTools, OutsideShipmentContext, UnknownTool
from app.config import Settings
from app.models import Shipment

MAX_TURNS = 5
MAX_TOOL_CALLS = 8
SHIPMENT_TIMEOUT = 30.0
REQUEST_TIMEOUT = 10.0

_FAILURE_REASONS = {
    "timeout": "The recommendation timed out.",
    "provider_error": "The recommendation provider was unavailable.",
    "malformed_output": "The provider returned an invalid response.",
    "invalid_target": "The proposed target was absent from the eligible options.",
    "unknown_tool": "The provider requested an unavailable tool.",
    "invalid_arguments": "The provider supplied invalid tool arguments.",
    "tool_error": "The requested logistics facts could not be retrieved.",
    "outside_shipment_context": "The provider requested another shipment.",
    "turn_limit": "The recommendation reached its model turn limit.",
    "tool_limit": "The recommendation reached its tool call limit.",
}


@dataclass(frozen=True)
class AgentResult:
    source: str
    model: str
    recommendation: Recommendation
    candidates: ObservedCandidates
    transcript: tuple[Message, ...]
    provider: str
    fallback_code: str | None = None

    @property
    def evidence(self) -> dict:
        return {
            "candidates": self.candidates.model_dump(mode="json"),
            "tool_results": [
                {"id": msg.tool_call_id, "name": msg.name, "result": json.loads(msg.content)}
                for msg in self.transcript if isinstance(msg, ToolResult)
            ],
        }


def provider_for(settings: Settings) -> LLMClient:
    if settings.llm_provider == "fake":
        return DemoProvider()
    from app.agent.providers.chat_completions import ChatCompletionsProvider

    return ChatCompletionsProvider(settings)


def run_agent(
    engine: Engine, shipment: Shipment, observed_at: datetime, provider: LLMClient,
    *, timeout: float | None = None,
) -> AgentResult:
    return asyncio.run(run_agent_async(engine, shipment, observed_at, provider, timeout=timeout))


async def run_agent_async(
    engine: Engine, shipment: Shipment, observed_at: datetime, provider: LLMClient,
    *, timeout: float | None = None,
) -> AgentResult:
    clock = asyncio.get_running_loop().time
    deadline = clock() + (SHIPMENT_TIMEOUT if timeout is None else min(timeout, SHIPMENT_TIMEOUT))
    registry = LogisticsTools(engine, shipment, observed_at)
    messages: list[Message] = [
        Prompt(
            "Review the scoped shipment using the available tools. Omit shipment_id. "
            "Check eligible alternatives for a delayed shipment. Return only a JSON object "
            "with exactly these fields: action, reason (1-500 characters), confidence (a number "
            "from 0 to 1), and the applicable target field. No markdown or other keys. "
            "For REROUTE include alternate_carrier_id, "
            "for REASSIGN_WAREHOUSE include alternate_warehouse_id. Only use observed targets. "
            "NOTIFY_CUSTOMER and NO_ACTION require no target."
        )
    ]
    definitions = registry.definitions()
    seen_ids: set[str] = set()

    def finish(proposal: Recommendation, code: str | None = None) -> AgentResult:
        return AgentResult(
            source="fallback" if code else provider.source,
            model=provider.model,
            recommendation=proposal,
            candidates=registry.candidates,
            transcript=tuple(messages),
            provider=provider.source,
            fallback_code=code,
        )

    def fallback(code: str) -> AgentResult:
        return finish(NoAction(action="NO_ACTION", reason=_FAILURE_REASONS[code], confidence=0), code)

    for _ in range(MAX_TURNS):
        request_deadline = min(deadline, clock() + REQUEST_TIMEOUT)
        remaining = request_deadline - clock()
        if remaining <= 0:
            return fallback("timeout")
        try:
            async with asyncio.timeout_at(request_deadline):
                reply = await provider.reply(
                    tuple(messages), definitions, timeout=remaining, max_retries=0
                )
        except TimeoutError:
            return fallback("timeout")
        except ValueError:
            return fallback("malformed_output")
        except Exception:
            return fallback("provider_error")
        if clock() >= request_deadline:
            return fallback("timeout")
        if not isinstance(reply, AssistantReply) or not isinstance(reply.tool_calls, tuple):
            return fallback("malformed_output")
        messages.append(reply)
        if not reply.tool_calls:
            if not isinstance(reply.content, str):
                return fallback("malformed_output")
            try:
                proposal = validate_recommendation(reply.content, registry.candidates)
            except UnobservedTarget:
                return fallback("invalid_target")
            except ValidationError:
                return fallback("malformed_output")
            return fallback("timeout") if clock() >= deadline else finish(proposal)

        for call in reply.tool_calls:
            if clock() >= deadline:
                return fallback("timeout")
            if len(seen_ids) >= MAX_TOOL_CALLS:
                return fallback("tool_limit")
            if (
                not isinstance(call, ToolCall)
                or not isinstance(call.id, str)
                or not call.id.strip()
                or call.id in seen_ids
                or not isinstance(call.name, str)
            ):
                return fallback("malformed_output")
            seen_ids.add(call.id)
            try:
                result = registry.call(call.name, call.arguments)
            except UnknownTool:
                return fallback("unknown_tool")
            except OutsideShipmentContext:
                return fallback("outside_shipment_context")
            except ValidationError:
                return fallback("invalid_arguments")
            except Exception:
                return fallback("tool_error")
            messages.append(ToolResult(call.id, call.name, json.dumps(result)))
    return fallback("timeout" if clock() >= deadline else "turn_limit")
