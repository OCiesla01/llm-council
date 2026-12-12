"""Adapter for the native Anthropic Messages API (streaming)."""

import json
from contextlib import aclosing
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from ..config import ANTHROPIC_MAX_TOKENS, ANTHROPIC_MAX_TOKENS_BY_MODEL
from .base import (
    Delta,
    ProviderError,
    StreamEvent,
    Usage,
    iter_sse_events,
    safe_error_message,
    short_api_error,
)

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2026-10-21"


def _to_usage(raw: Dict[str, Any]) -> Usage:
    """Build Usage from Anthropic usage fields (the API reports no cost)."""
    return Usage(
        input_tokens=int(raw.get("input_tokens") or 0),
        output_tokens=int(raw.get("output_tokens") or 0),
        cost=None,
        raw=raw,
    )


class AnthropicProvider:
    """Messages API: system prompt is top-level and max_tokens is required."""

    def __init__(
        self,
        api_key: str,
        *,
        max_tokens: int = ANTHROPIC_MAX_TOKENS,
        max_tokens_by_model: Optional[Dict[str, int]] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self._api_key = api_key
        self.max_tokens = max_tokens
        self.max_tokens_by_model = dict(
            ANTHROPIC_MAX_TOKENS_BY_MODEL if max_tokens_by_model is None else max_tokens_by_model
        )
        self._transport = transport

    def __repr__(self) -> str:
        # Never show the key
        return "AnthropicProvider()"

    def build_payload(
        self, model: str, messages: List[Dict[str, Any]], system: Optional[str]
    ) -> Dict[str, Any]:
        """Request body; role "system" messages are lifted to the top-level system."""
        system_parts = [system] if system else []
        chat = []
        for message in messages:
            if message.get("role") == "system":
                if message.get("content"):
                    system_parts.append(message["content"])
            else:
                chat.append(message)

        payload: Dict[str, Any] = {
            "model": model,
            "max_tokens": self.max_tokens_by_model.get(model, self.max_tokens),
            "stream": True,
            "messages": chat,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        return payload

    async def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        system: Optional[str] = None,
        *,
        timeout: float = 120.0,
    ) -> AsyncIterator[StreamEvent]:
        """Stream one message as Delta / Usage / ProviderError events."""
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        payload = self.build_payload(model, messages, system)

        usage_raw: Dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
                async with client.stream("POST", ANTHROPIC_API_URL, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    # aclosing: the message_stop break must close the SSE parser too
                    async with aclosing(iter_sse_events(response)) as sse_events:
                        async for event_name, data in sse_events:
                            event = json.loads(data)
                            if not isinstance(event, dict):
                                continue
                            kind = event.get("type") or event_name

                            if kind == "message_start":
                                usage = (event.get("message") or {}).get("usage") or {}
                                usage_raw.update(usage)
                            elif kind == "content_block_delta":
                                delta = event.get("delta") or {}
                                # Only text; thinking and other delta types are ignored
                                if delta.get("type") == "text_delta" and delta.get("text"):
                                    yield Delta(delta["text"])
                            elif kind == "message_delta":
                                # Counts here are cumulative; the last one wins
                                usage_raw.update(event.get("usage") or {})
                            elif kind == "message_stop":
                                break
                            elif kind == "error":
                                # Usage seen so far still counts towards the cost
                                if usage_raw:
                                    yield _to_usage(usage_raw)
                                yield ProviderError(short_api_error(event.get("error")))
                                return
                            # ping and unknown event types are ignored
        except Exception as e:
            if usage_raw:
                yield _to_usage(usage_raw)
            yield ProviderError(safe_error_message(e))
            return

        if usage_raw:
            yield _to_usage(usage_raw)
