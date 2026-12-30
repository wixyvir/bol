"""The one small interface between the game and a language model.

Everything else depends on :class:`LLM` only, so tests use a fake and any OpenAI-compatible
endpoint works.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import httpx2
from openai import AsyncOpenAI, OpenAIError, omit

from bol.config import LLMSettings


class LLMError(Exception):
    """The model could not answer: network, quota, timeout, bad response."""


@dataclass(frozen=True)
class LLMRequest:
    system: str
    user: str
    tools: Sequence[Mapping[str, Any]] = ()
    """Tool definitions in the OpenAI format. When given, the model must call at least one."""
    tags: Mapping[str, str] = field(default_factory=dict[str, str])
    """Who asks and why (round, bot, trigger). Only logged, never sent."""
    max_tokens: int | None = None
    timeout_s: float | None = None
    """Override the configured limits, for the rare long answer."""


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: str
    """JSON written by the model: may be anything."""


@dataclass(frozen=True)
class LLMReply:
    text: str = ""
    reasoning: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cut_short: bool = False
    """It ran into ``max_tokens``, maybe while still reasoning."""


class LLM(Protocol):
    async def complete(self, request: LLMRequest) -> LLMReply:
        """Answer the request, or raise :class:`LLMError`."""
        ...

    async def aclose(self) -> None: ...


class OpenAILLM:
    """Any OpenAI-compatible chat completions endpoint. The SDK retries with backoff."""

    def __init__(
        self, settings: LLMSettings, http_client: httpx2.AsyncClient | None = None
    ) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(
            api_key=settings.api_key.get_secret_value(),
            base_url=settings.base_url,
            timeout=settings.timeout_s,
            max_retries=settings.max_retries,
            http_client=http_client,
        )

    async def complete(self, request: LLMRequest) -> LLMReply:
        try:
            response = await self._client.chat.completions.create(
                model=self._settings.model,
                messages=[
                    {"role": "system", "content": request.system},
                    {"role": "user", "content": request.user},
                ],
                max_tokens=request.max_tokens or self._settings.max_tokens,
                timeout=request.timeout_s or self._settings.timeout_s,
                tools=cast(Any, list(request.tools)) if request.tools else omit,
                tool_choice="required" if request.tools else omit,
                # Free text setting: each provider has its own list of accepted values.
                reasoning_effort=cast(Any, self._settings.reasoning_effort) or omit,
            )
        except OpenAIError as e:
            raise LLMError(f"{type(e).__name__}: {e}") from e
        if not response.choices:
            raise LLMError("the response has no choices")
        message = response.choices[0].message
        text, reasoning = split_content(message.content)
        usage = response.usage
        return LLMReply(
            text=text,
            reasoning=reasoning,
            tool_calls=tuple(
                ToolCall(call.function.name, call.function.arguments)
                for call in message.tool_calls or ()
                if call.type == "function"
            ),
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            cut_short=response.choices[0].finish_reason == "length",
        )

    async def aclose(self) -> None:
        await self._client.close()


def split_content(content: object) -> tuple[str, str]:
    """Split message content into (text, reasoning).

    OpenAI sends a string. Mistral's reasoning models send a list of chunks instead:
    ``{"type": "thinking", "thinking": [{"type": "text", "text": ...}]}`` then
    ``{"type": "text", "text": ...}``.
    """
    if isinstance(content, str):
        return content.strip(), ""
    if not isinstance(content, list):
        return "", ""
    text: list[str] = []
    reasoning: list[str] = []
    for chunk in cast(list[Any], content):
        if not isinstance(chunk, dict):
            continue
        fields = cast(dict[str, Any], chunk)
        if fields.get("type") == "thinking":
            inner = fields.get("thinking")
            reasoning.append(inner if isinstance(inner, str) else split_content(inner)[0])
        elif isinstance(fields.get("text"), str):
            text.append(fields["text"])
    return "".join(text).strip(), "".join(reasoning).strip()
