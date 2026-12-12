"""Provider interface, stream event types and shared helpers."""

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Protocol, Tuple, Union

import httpx


@dataclass
class Delta:
    """A fragment of generated text."""
    text: str


@dataclass
class Usage:
    """Token usage of one call (and cost in USD if the API reports it)."""
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Optional[float] = None
    raw: Optional[Dict[str, Any]] = None


@dataclass
class ProviderError:
    """A short, safe error message (never contains keys, URLs or bodies)."""
    message: str


StreamEvent = Union[Delta, Usage, ProviderError]


class Provider(Protocol):
    """
    Common interface of all adapters.

    `stream` is an async generator: it yields Delta fragments, at most one
    Usage at the end, and a ProviderError (after which it stops). Usage seen
    before an error is yielded just before the ProviderError. It never
    raises for provider or network failures.
    """

    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        system: Optional[str] = None,
        *,
        timeout: float,
    ) -> AsyncIterator[StreamEvent]: ...


def safe_error_message(error: BaseException) -> str:
    """
    Turn an exception into a short message that is safe to store and show.

    Never includes request headers, URLs or response bodies, so API keys
    cannot leak through it.

    Args:
        error: The exception raised by a model call

    Returns:
        Short message such as "HTTP 429 Too Many Requests" or "Timeout"
    """
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        reason = error.response.reason_phrase or ""
        return f"HTTP {status} {reason}".strip()
    if isinstance(error, (httpx.TimeoutException, asyncio.TimeoutError)):
        return "Timeout"
    if isinstance(error, (httpx.ConnectError, httpx.NetworkError, httpx.RemoteProtocolError)):
        return "Connection error"
    if isinstance(error, (KeyError, IndexError, ValueError, TypeError, AttributeError)):
        return "Invalid response from provider"
    return type(error).__name__


def short_api_error(error: Any) -> str:
    """
    Short message for an error object sent inside a stream.

    Only the error code or type is kept; the provider's message text is
    dropped because it may echo request details.
    """
    code = None
    if isinstance(error, dict):
        code = error.get("code") or error.get("type")
    if isinstance(code, (str, int)) and not isinstance(code, bool):
        return f"Provider error: {str(code)[:40]}"
    return "Provider error"


async def iter_sse_events(response: httpx.Response) -> AsyncIterator[Tuple[Optional[str], str]]:
    """
    Parse a Server-Sent Events body into (event name, data) pairs.

    Lines are buffered by httpx across network chunks. Comment lines
    (starting with ":", e.g. ": OPENROUTER PROCESSING") and unknown fields
    are skipped; multi-line data is joined with "\\n".
    """
    event: Optional[str] = None
    data_lines: List[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data_lines:
                yield event, "\n".join(data_lines)
            event, data_lines = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "data":
            data_lines.append(value)
        elif field == "event":
            event = value
    if data_lines:
        yield event, "\n".join(data_lines)


async def collect(
    provider: Provider,
    model: str,
    messages: List[Dict[str, Any]],
    system: Optional[str] = None,
    timeout: float = 120.0,
    on_delta: Optional[Callable[[str], None]] = None,
) -> Tuple[Optional[str], Optional[Usage], Optional[str]]:
    """
    Drain a provider stream into the full text.

    The timeout covers the whole call. Cancellation propagates and closes
    the underlying connection. `on_delta` (sync) is called with every text
    fragment as it arrives, e.g. to stream it to the browser.

    Returns:
        Tuple of (text or None, usage or None, short error or None).
        On error the text is None.
    """
    async def drain():
        parts: List[str] = []
        usage: Optional[Usage] = None
        async with aclosing(provider.stream(model, messages, system, timeout=timeout)) as events:
            async for event in events:
                if isinstance(event, Delta):
                    parts.append(event.text)
                    if on_delta is not None:
                        on_delta(event.text)
                elif isinstance(event, Usage):
                    usage = event
                elif isinstance(event, ProviderError):
                    return None, usage, event.message
        return "".join(parts), usage, None

    try:
        return await asyncio.wait_for(drain(), timeout)
    except Exception as e:
        return None, None, safe_error_message(e)
