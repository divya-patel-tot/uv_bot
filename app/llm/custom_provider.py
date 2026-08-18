import json
import time
from typing import Any, AsyncIterator

import httpx

from app.llm.base import LLMChunk, LLMProvider, LLMResponse, LLMUpstreamError

TIMEOUT_SECONDS = 30.0


def _extract_by_path(data: Any, dot_path: str) -> str:
    """Best-effort dot-notation extraction, e.g. 'data.choices.0.message.content'.

    This is intentionally minimal - a full JSON transformation DSL is scope
    creep for an MVP. Owner-provided custom endpoints with a non-OpenAI
    response shape are a "best effort" feature; document the limitation.
    """
    current = data
    for part in dot_path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise LLMUpstreamError(f"cannot resolve response_path segment '{part}'")
    if not isinstance(current, str):
        raise LLMUpstreamError("response_path did not resolve to a string")
    return current


class CustomAPIProvider(LLMProvider):
    """Wraps an owner-provided LLM/API endpoint. config keys: endpoint_url,
    auth_header_name, auth_header_value (decrypted), request_format,
    response_path, temperature, max_tokens.

    Owner-provided endpoints are unpredictable, so timeout/connection errors
    are handled distinctly and every failure degrades to a graceful fallback
    message for the visitor rather than ever crashing the server process.
    """

    def _headers(self, config: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if config.get("auth_header_name") and config.get("auth_header_value"):
            headers[config["auth_header_name"]] = config["auth_header_value"]
        return headers

    def _body(self, messages: list[dict], config: dict) -> dict:
        if config.get("request_format") == "custom":
            return {"messages": messages}
        # openai_compatible - the shape most self-hosted LLM servers accept.
        return {
            "model": config.get("model", "default"),
            "messages": messages,
            "temperature": config.get("temperature", 0.7),
            "max_tokens": config.get("max_tokens", 1024),
        }

    def _extract_content(self, data: dict, config: dict) -> str:
        if config.get("request_format") == "custom" and config.get("response_path"):
            return _extract_by_path(data, config["response_path"])
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMUpstreamError(f"unexpected response shape from custom endpoint: {exc}") from exc

    async def generate(self, messages: list[dict], config: dict) -> LLMResponse:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
                response = await client.post(
                    config["endpoint_url"], headers=self._headers(config), json=self._body(messages, config)
                )
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise LLMUpstreamError(f"custom endpoint timed out: {exc}") from exc
        except httpx.ConnectError as exc:
            raise LLMUpstreamError(f"could not connect to custom endpoint: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise LLMUpstreamError(f"custom endpoint returned {exc.response.status_code}") from exc

        latency_ms = int((time.monotonic() - start) * 1000)
        content = self._extract_content(data, config)
        tokens_used = None
        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict):
            tokens_used = usage.get("total_tokens")
        return LLMResponse(content=content, tokens_used=tokens_used, latency_ms=latency_ms)

    async def stream(self, messages: list[dict], config: dict) -> AsyncIterator[LLMChunk]:
        # Real token streaming is only attempted for the openai_compatible
        # shape, since SSE line parsing for an arbitrary "custom" shape
        # can't be generalized safely. "custom" falls back to a single
        # chunk once the full (non-streamed) response is available.
        if config.get("request_format") != "openai_compatible":
            response = await self.generate(messages, config)
            yield LLMChunk(delta=response.content, tokens_used=response.tokens_used, done=True)
            return

        body = self._body(messages, config)
        body["stream"] = True
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
                async with client.stream(
                    "POST", config["endpoint_url"], headers=self._headers(config), json=body
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[len("data:") :].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            event = json.loads(payload)
                            delta = event["choices"][0]["delta"].get("content")
                        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                            continue
                        if delta:
                            yield LLMChunk(delta=delta)
        except httpx.TimeoutException as exc:
            raise LLMUpstreamError(f"custom endpoint timed out: {exc}") from exc
        except httpx.ConnectError as exc:
            raise LLMUpstreamError(f"could not connect to custom endpoint: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise LLMUpstreamError(f"custom endpoint returned {exc.response.status_code}") from exc
