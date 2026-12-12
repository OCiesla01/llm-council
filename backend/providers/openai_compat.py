"""Adapter for any API in the OpenAI chat completions format (streaming)."""

import json
from contextlib import aclosing
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from .base import (
    Delta,
    ProviderError,
    StreamEvent,
    Usage,
    iter_sse_events,
    safe_error_message,
    short_api_error,
)


def _to_usage(raw: Dict[str, Any]) -> Usage:
    """Build Usage from an OpenAI-style usage object (cost if reported)."""
    cost = raw.get("cost")
    return Usage(
        input_tokens=int(raw.get("prompt_tokens") or 0),
        output_tokens=int(raw.get("completion_tokens") or 0),
        cost=float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
        raw=raw,
    )


class OpenAICompatProvider:
    """
    One class for OpenRouter, OpenAI, Google (OpenAI endpoint), xAI, DeepSeek,
    Z.ai and Moonshot. They differ only by base URL, key and whether
    stream_options.include_usage has to be sent.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        send_include_usage: bool,
        extra_headers: Optional[Dict[str, str]] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.send_include_usage = send_include_usage
        self.extra_headers = dict(extra_headers or {})
        self._transport = transport

    def __repr__(self) -> str:
        # Never show the key
        return f"OpenAICompatProvider(base_url={self.base_url!r})"

    async def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        system: Optional[str] = None,
        *,
        timeout: float = 120.0,
    ) -> AsyncIterator[StreamEvent]:
        """Stream one chat completion as Delta / Usage / ProviderError events."""
        payload_messages = list(messages)
        if system:
            payload_messages = [{"role": "system", "content": system}] + payload_messages

        payload: Dict[str, Any] = {"model": model, "messages": payload_messages, "stream": True}
        if self.send_include_usage:
            payload["stream_options"] = {"include_usage": True}

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }

        usage_raw: Optional[Dict[str, Any]] = None
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
                async with client.stream(
                    "POST", f"{self.base_url}/chat/completions", headers=headers, json=payload
                ) as response:
                    response.raise_for_status()
                    # aclosing: the [DONE] break must close the SSE parser too
                    async with aclosing(iter_sse_events(response)) as sse_events:
                        async for _event, data in sse_events:
                            if data.strip() == "[DONE]":
                                break
                            chunk = json.loads(data)
                            if not isinstance(chunk, dict):
                                continue

                            # Mid-stream error (e.g. OpenRouter after HTTP 200)
                            if chunk.get("error"):
                                # Usage seen so far still counts towards the cost
                                if usage_raw is not None:
                                    yield _to_usage(usage_raw)
                                yield ProviderError(short_api_error(chunk["error"]))
                                return

                            # Usage arrives in a chunk with "choices": [], on the
                            # last content chunk, or in an extra empty-delta chunk;
                            # keep the last one seen.
                            if isinstance(chunk.get("usage"), dict):
                                usage_raw = chunk["usage"]

                            choices = chunk.get("choices") or []
                            if choices and isinstance(choices[0], dict):
                                delta = choices[0].get("delta") or {}
                                # Only content; reasoning_content and other fields are ignored
                                text = delta.get("content") if isinstance(delta, dict) else None
                                if isinstance(text, str) and text:
                                    yield Delta(text)
        except Exception as e:
            if usage_raw is not None:
                yield _to_usage(usage_raw)
            yield ProviderError(safe_error_message(e))
            return

        if usage_raw is not None:
            yield _to_usage(usage_raw)
