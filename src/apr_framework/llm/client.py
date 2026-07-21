"""Credential-safe, injectable client for the OpenAI-compatible GPT@RUB API."""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Sequence, Union


class LLMClientError(RuntimeError):
    """Actionable LLM configuration or request failure."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass
class LLMReply:
    """Small provider-neutral completion response."""

    content: str
    model: str = ""
    finish_reason: Optional[str] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    duration_seconds: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OpenAIRequestOptions:
    """Explicit request policy for an OpenAI-compatible provider.

    GPT@RUB's current GPT-5 chat gateway accepts minimal non-streaming chat
    completions but rejects ``temperature``, ``max_tokens`` and
    ``max_completion_tokens``.  This policy is explicit and configurable so
    compatibility never depends on a model-name prefix guess.
    """

    endpoint: str = "chat_completions"
    token_limit_parameter: str = "none"
    include_temperature: bool = False

    def __post_init__(self) -> None:
        if self.endpoint != "chat_completions":
            raise ValueError("only the verified chat_completions endpoint is supported")
        if self.token_limit_parameter not in {
            "none", "max_tokens", "max_completion_tokens"
        }:
            raise ValueError("unknown token-limit parameter")

    @classmethod
    def from_environment(cls) -> "OpenAIRequestOptions":
        temperature = os.environ.get(
            "GPT_RUB_TEMPERATURE_SUPPORTED", "false"
        ).strip().lower()
        if temperature not in {"true", "false"}:
            raise LLMClientError(
                "GPT_RUB_TEMPERATURE_SUPPORTED must be true or false"
            )
        return cls(
            endpoint=os.environ.get(
                "GPT_RUB_ENDPOINT", "chat_completions"
            ).strip().lower(),
            token_limit_parameter=os.environ.get(
                "GPT_RUB_TOKEN_PARAMETER", "none"
            ).strip().lower(),
            include_temperature=temperature == "true",
        )


class LLMClient(Protocol):
    """Injectable non-streaming chat-completion interface."""

    def complete(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout_seconds: float,
    ) -> LLMReply:
        """Return one non-streaming assistant response."""


class OpenAIChatClient:
    """Real GPT@RUB client implemented with the official ``openai`` package."""

    def __init__(
        self, *, api_key: str, base_url: str,
        request_options: Optional[OpenAIRequestOptions] = None,
        sdk_client: Optional[Any] = None,
    ) -> None:
        if not api_key:
            raise LLMClientError("GPT_RUB_API_KEY is not configured")
        if not base_url:
            raise LLMClientError("GPT_RUB_BASE_URL is not configured")
        self.request_options = request_options or OpenAIRequestOptions()
        if sdk_client is None:
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise LLMClientError(
                    "the OpenAI package is missing; install apr-framework[llm]"
                ) from exc
            # Disable SDK retries: the framework owns and records the bounded
            # retry policy, making query accounting deterministic and auditable.
            sdk_client = OpenAI(
                api_key=api_key, base_url=base_url, max_retries=0
            )
        self._client = sdk_client
        self.base_url = base_url.rstrip("/")

    @classmethod
    def from_environment(cls) -> "OpenAIChatClient":
        return cls(
            api_key=os.environ.get("GPT_RUB_API_KEY", ""),
            base_url=os.environ.get("GPT_RUB_BASE_URL", ""),
            request_options=OpenAIRequestOptions.from_environment(),
        )

    def complete(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout_seconds: float,
    ) -> LLMReply:
        if not model:
            raise LLMClientError(
                "no model configured; pass --model or set GPT_RUB_MODEL"
            )
        started = time.perf_counter()
        request: Dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "stream": False,
            "timeout": timeout_seconds,
        }
        if self.request_options.include_temperature:
            request["temperature"] = temperature
        if self.request_options.token_limit_parameter != "none":
            request[self.request_options.token_limit_parameter] = max_tokens
        try:
            response = self._client.chat.completions.create(**request)
        except Exception as exc:  # provider exception types vary by SDK version
            name = type(exc).__name__
            message = str(exc)
            transient = name in {
                "APITimeoutError", "APIConnectionError", "RateLimitError",
                "InternalServerError",
            } or any(code in message.lower() for code in (
                "timeout", "timed out", "rate limit", "temporarily",
                "connection", "502", "503", "504",
            ))
            if any(term in message.lower() for term in (
                "context length", "maximum context", "token limit",
            )):
                message = "request exceeds the model context/token limit"
                transient = False
            elif any(term in message.lower() for term in (
                "model_not_found", "unsupported model", "does not exist",
            )):
                message = "configured model is unavailable or unsupported"
                transient = False
            raise LLMClientError(message, transient=transient) from exc
        duration = time.perf_counter() - started
        if not getattr(response, "choices", None):
            raise LLMClientError("LLM response contained no choices")
        choice = response.choices[0]
        content = getattr(choice.message, "content", None) or ""
        usage = getattr(response, "usage", None)
        return LLMReply(
            content=content,
            model=getattr(response, "model", model) or model,
            finish_reason=getattr(choice, "finish_reason", None),
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
            total_tokens=getattr(usage, "total_tokens", None),
            duration_seconds=duration,
            metadata={
                "endpoint": self.request_options.endpoint,
                "token_limit_parameter": self.request_options.token_limit_parameter,
                "temperature_included": self.request_options.include_temperature,
                "stream": False,
            },
        )


class ScriptedLLMClient:
    """Deterministic test double; it never opens a network connection."""

    def __init__(
        self, responses: Sequence[Union[str, LLMReply, BaseException]]
    ) -> None:
        self._responses = list(responses)
        self.calls: List[Dict[str, Any]] = []

    def complete(
        self,
        messages: Sequence[Dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout_seconds: float,
    ) -> LLMReply:
        self.calls.append({
            "messages": [dict(item) for item in messages],
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "timeout_seconds": timeout_seconds,
        })
        if not self._responses:
            raise LLMClientError("scripted client has no response left")
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, LLMReply):
            return response
        return LLMReply(
            content=str(response), model=model, finish_reason="stop",
            duration_seconds=0.001,
        )
