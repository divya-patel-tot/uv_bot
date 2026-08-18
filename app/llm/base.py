from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator


@dataclass
class LLMResponse:
    content: str
    tokens_used: int | None
    latency_ms: int


@dataclass
class LLMChunk:
    delta: str
    tokens_used: int | None = None
    done: bool = False


class LLMProviderError(Exception):
    """Base class for provider errors the chat endpoint knows how to map to
    a safe visitor-facing message vs. an owner-facing bot error state."""


class LLMRateLimitError(LLMProviderError):
    """Upstream provider rate-limited us - surfaced to the visitor as
    'the bot is receiving too many requests right now', not a stack trace."""


class LLMAuthError(LLMProviderError):
    """Invalid/revoked API key - this is actionable by the OWNER, not the
    anonymous visitor, so it must never leak to the widget. Caller sets
    Bot.last_error instead."""


class LLMUpstreamError(LLMProviderError):
    """Timeout, connection failure, or any other upstream failure that
    should fail this one chat turn gracefully without crashing the server."""


class LLMProvider(ABC):
    """Single interface both the Groq path and the owner's custom-endpoint
    path implement, so chat-handling code never branches on provider type
    itself - see app.llm.factory.get_llm_provider for the one place that
    branching happens. Adding a third provider later means adding one class
    here, not touching Section 7's chat logic.
    """

    @abstractmethod
    async def generate(self, messages: list[dict], config: dict) -> LLMResponse: ...

    @abstractmethod
    def stream(self, messages: list[dict], config: dict) -> AsyncIterator[LLMChunk]: ...
