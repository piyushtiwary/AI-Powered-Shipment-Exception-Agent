"""Chat Completions translation shared by the DeepSeek and OpenAI endpoints."""

import json

from openai import APIResponseValidationError, APITimeoutError, AsyncOpenAI
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionAssistantMessageParam,
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
)
from openai.types.shared_params import FunctionDefinition

from app.agent.providers import (
    AssistantReply,
    Message,
    Prompt,
    ToolCall,
    ToolDefinition,
    ToolResult,
)
from app.config import Settings


def _message(message: Message) -> ChatCompletionMessageParam:
    if isinstance(message, Prompt):
        return {"role": "user", "content": message.content}
    if isinstance(message, ToolResult):
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}

    assistant: ChatCompletionAssistantMessageParam = {"role": "assistant", "content": message.content}
    if message.tool_calls:
        assistant["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in message.tool_calls
        ]
    return assistant


def _reply(completion: ChatCompletion) -> AssistantReply:
    if not isinstance(completion, ChatCompletion) or len(completion.choices) != 1:
        raise ValueError("Expected one completion choice")
    choice = completion.choices[0]
    message = choice.message
    calls = []
    for call in message.tool_calls or ():
        if call.type != "function":
            raise ValueError("Expected a function call")
        arguments = json.loads(call.function.arguments)
        if not isinstance(arguments, dict):
            raise ValueError("Expected a JSON arguments object")
        calls.append(ToolCall(call.id, call.function.name, arguments))

    if choice.finish_reason != ("tool_calls" if calls else "stop") or message.refusal:
        raise ValueError("Incomplete recommendation")
    usage = completion.usage
    tokens = None
    if usage:
        tokens = {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
        }
        for field in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
            count = getattr(usage, field, None)
            if isinstance(count, int):
                tokens[field] = count
    return AssistantReply(
        content=message.content, tool_calls=tuple(calls), usage=tokens, reported_model=completion.model,
    )


class ChatCompletionsProvider:
    def __init__(self, settings: Settings):
        self.source: str = settings.llm_provider
        self.model = settings.llm_model
        if self.source == "deepseek":
            self._base_url = "https://api.deepseek.com"
            self._key = settings.deepseek_api_key
        elif self.source == "openai":
            self._base_url = "https://api.openai.com/v1"
            self._key = settings.openai_api_key
        else:
            raise ValueError("Expected a live provider")

    async def reply(
        self, messages: tuple[Message, ...], tools: list[ToolDefinition], *, timeout: float, max_retries: int
    ) -> AssistantReply:
        functions: list[ChatCompletionToolParam] = [
            {"type": "function", "function": FunctionDefinition(**definition)} for definition in tools
        ]
        key = self._key.get_secret_value()
        async with AsyncOpenAI(
            base_url=self._base_url,
            api_key=key,
            # Keep the selected credential authoritative over SDK environment headers.
            default_headers={"Authorization": f"Bearer {key}"},
            timeout=timeout,
            max_retries=max_retries,
            _strict_response_validation=True,
        ) as client:
            try:
                completion = await client.chat.completions.create(
                    model=self.model,
                    messages=[_message(msg) for msg in messages],
                    tools=functions,
                    extra_body={"thinking": {"type": "disabled"}} if self.source == "deepseek" else None,
                )
            except APITimeoutError as exc:
                raise TimeoutError("Provider timed out") from exc
            except APIResponseValidationError as exc:
                raise ValueError("Malformed completion") from exc
        return _reply(completion)
