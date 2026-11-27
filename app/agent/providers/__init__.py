"""Provider-neutral messages exchanged with the recommendation agent."""

from dataclasses import dataclass
from typing import Any, Protocol, TypedDict


class ToolDefinition(TypedDict):
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Prompt:
    content: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class AssistantReply:
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    usage: dict[str, int] | None = None
    reported_model: str | None = None


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    name: str
    content: str


type Message = Prompt | AssistantReply | ToolResult


class LLMClient(Protocol):
    source: str
    model: str

    async def reply(
        self, messages: tuple[Message, ...], tools: list[ToolDefinition], *, timeout: float, max_retries: int
    ) -> AssistantReply:
        """Apply timeout (seconds) and max_retries to the SDK request.

        Propagate cancellation. Translate SDK timeouts to TimeoutError and malformed
        provider payloads to ValueError.
        """
        ...
