"""Shared GPT@RUB client abstractions used by Assignments 4 and 5.

The package deliberately imports no third-party dependency at module import
time.  The OpenAI package is loaded only when a real client is constructed, so
CLI help, package imports, and deterministic tests work without credentials.
"""

from .client import (
    LLMClient,
    LLMClientError,
    LLMReply,
    OpenAIChatClient,
    OpenAIRequestOptions,
    ScriptedLLMClient,
)

__all__ = [
    "LLMClient", "LLMClientError", "LLMReply", "OpenAIChatClient",
    "OpenAIRequestOptions", "ScriptedLLMClient",
]
