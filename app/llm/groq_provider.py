import time
from typing import AsyncIterator

import groq

from app.llm.base import LLMAuthError, LLMChunk, LLMProvider, LLMRateLimitError, LLMResponse, LLMUpstreamError


class GroqProvider(LLMProvider):
    """Wraps the official `groq` SDK. config keys: api_key, model,
    temperature, max_tokens.
    """

    async def generate(self, messages: list[dict], config: dict) -> LLMResponse:
        client = groq.AsyncGroq(api_key=config["api_key"])
        start = time.monotonic()
        try:
            completion = await client.chat.completions.create(
                model=config["model"],
                messages=messages,
                temperature=config.get("temperature", 0.7),
                max_tokens=config.get("max_tokens", 1024),
                reasoning_format="hidden",
            )
        except groq.RateLimitError as exc:
            raise LLMRateLimitError(str(exc)) from exc
        except groq.AuthenticationError as exc:
            raise LLMAuthError(str(exc)) from exc
        except (groq.APIConnectionError, groq.APITimeoutError, groq.APIError) as exc:
            raise LLMUpstreamError(str(exc)) from exc

        latency_ms = int((time.monotonic() - start) * 1000)
        content = completion.choices[0].message.content or ""
        tokens_used = getattr(completion.usage, "total_tokens", None) if completion.usage else None
        return LLMResponse(content=content, tokens_used=tokens_used, latency_ms=latency_ms)

    async def stream(self, messages: list[dict], config: dict) -> AsyncIterator[LLMChunk]:
        client = groq.AsyncGroq(api_key=config["api_key"])
        try:
            stream = await client.chat.completions.create(
                model=config["model"],
                messages=messages,
                temperature=config.get("temperature", 0.7),
                max_tokens=config.get("max_tokens", 1024),
                stream=True,
                reasoning_format="hidden",
            )
            async for event in stream:
                delta = event.choices[0].delta.content if event.choices else None
                if delta:
                    yield LLMChunk(delta=delta)
        except groq.RateLimitError as exc:
            raise LLMRateLimitError(str(exc)) from exc
        except groq.AuthenticationError as exc:
            raise LLMAuthError(str(exc)) from exc
        except (groq.APIConnectionError, groq.APITimeoutError, groq.APIError) as exc:
            raise LLMUpstreamError(str(exc)) from exc


async def list_groq_models(api_key: str | None) -> list[str]:
    """Live model list from Groq, falling back to a small hardcoded list if
    the call fails - so the frontend dropdown doesn't silently go stale as
    Groq's catalog changes, but also doesn't hard-fail if Groq is down or no
    key is configured yet.
    """
    # Current as of 2026-08-18. Groq deprecated the llama-3.x chat models on
    # 2026-08-16 (mixtral-8x7b-32768 and gemma2-9b-it were already retired
    # earlier); openai/gpt-oss-* is the current recommended migration
    # target. This list is only a fallback for when the live /models call
    # below fails or no key is configured - Groq's catalog changes, so
    # prefer keeping the live call working over hand-maintaining this.
    fallback = [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "groq/compound",
        "groq/compound-mini",
    ]
    if not api_key:
        return fallback
    try:
        client = groq.AsyncGroq(api_key=api_key)
        models = await client.models.list()
        ids = [m.id for m in models.data]
        return ids or fallback
    except Exception:
        return fallback
