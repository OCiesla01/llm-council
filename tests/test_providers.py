"""Adapter tests with mocked streams (httpx.MockTransport); no network access."""

import asyncio
import json

import httpx
import pytest

from backend.providers.anthropic import ANTHROPIC_VERSION, AnthropicProvider
from backend.providers.base import (
    Delta,
    ProviderError,
    Usage,
    collect,
    safe_error_message,
)
from backend.providers.openai_compat import OpenAICompatProvider

SECRET = "sk-test-secret-value-123"
USER = [{"role": "user", "content": "Hi"}]


def _sse(*items):
    """Build an SSE body; strings are sent verbatim, dicts as data lines."""
    parts = []
    for item in items:
        parts.append(item if isinstance(item, str) else f"data: {json.dumps(item)}\n\n")
    return "".join(parts)


class Recorder:
    """MockTransport handler that records requests and returns a fixed response."""

    def __init__(self, body="", status=200, chunks=None):
        self.body = body
        self.status = status
        self.chunks = chunks
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.chunks is not None:
            # Body delivered in arbitrary network chunks
            return httpx.Response(self.status, stream=_ByteStream(self.chunks))
        return httpx.Response(self.status, text=self.body, headers={"content-type": "text/event-stream"})

    @property
    def payload(self):
        return json.loads(self.requests[-1].content)


class _ByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk.encode()


def _events(provider, model="m", messages=USER, system=None):
    async def go():
        return [e async for e in provider.stream(model, messages, system, timeout=5.0)]
    return asyncio.run(go())


def _text(events):
    return "".join(e.text for e in events if isinstance(e, Delta))


def _openai(recorder, send_include_usage=False):
    return OpenAICompatProvider(
        "https://example.invalid/v1", SECRET,
        send_include_usage=send_include_usage, transport=httpx.MockTransport(recorder),
    )


def _anthropic(recorder, **kwargs):
    return AnthropicProvider(SECRET, transport=httpx.MockTransport(recorder), **kwargs)


def _assert_no_secret(events):
    for event in events:
        assert SECRET not in repr(event)


# --- OpenAICompatProvider ---

def test_openai_comments_done_and_text():
    rec = Recorder(_sse(
        ": OPENROUTER PROCESSING\n\n",
        {"choices": [{"delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"delta": {"content": "Hel"}}], "unknown_field": 1},
        ": keep-alive\n\n",
        {"choices": [{"delta": {"content": "lo"}}]},
        "data: [DONE]\n\n",
        {"choices": [{"delta": {"content": "AFTER DONE"}}]},
    ))
    events = _events(_openai(rec))
    assert _text(events) == "Hello"
    assert not any(isinstance(e, (Usage, ProviderError)) for e in events)


def test_openai_request_shape_and_headers():
    rec = Recorder(_sse("data: [DONE]\n\n"))
    _events(_openai(rec), model="vendor/model", system="Be brief")
    request = rec.requests[0]
    assert str(request.url) == "https://example.invalid/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    assert rec.payload["stream"] is True
    assert rec.payload["model"] == "vendor/model"
    assert rec.payload["messages"] == [{"role": "system", "content": "Be brief"}] + USER
    assert "stream_options" not in rec.payload


def test_openai_include_usage_sent_when_enabled():
    rec = Recorder(_sse("data: [DONE]\n\n"))
    _events(_openai(rec, send_include_usage=True))
    assert rec.payload["stream_options"] == {"include_usage": True}


def test_openai_usage_in_final_chunk_with_empty_choices():
    # OpenAI / Moonshot style
    rec = Recorder(_sse(
        {"choices": [{"delta": {"content": "ok"}}], "usage": None},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}},
        "data: [DONE]\n\n",
    ))
    events = _events(_openai(rec))
    assert _text(events) == "ok"
    assert events[-1] == Usage(10, 3, None, {"prompt_tokens": 10, "completion_tokens": 3})
    assert sum(isinstance(e, Usage) for e in events) == 1


def test_openai_usage_on_last_content_chunk():
    # DeepSeek style
    rec = Recorder(_sse(
        {"choices": [{"delta": {"content": "a"}}]},
        {"choices": [{"delta": {"content": "b"}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
        "data: [DONE]\n\n",
    ))
    events = _events(_openai(rec))
    assert _text(events) == "ab"
    assert isinstance(events[-1], Usage)
    assert (events[-1].input_tokens, events[-1].output_tokens) == (5, 2)


def test_openai_usage_in_extra_empty_delta_chunk_with_cost():
    # OpenRouter style
    rec = Recorder(_sse(
        {"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]},
        {"choices": [{"delta": {"content": ""}, "finish_reason": None}],
         "usage": {"prompt_tokens": 7, "completion_tokens": 1, "cost": 0.00042}},
        "data: [DONE]\n\n",
    ))
    events = _events(_openai(rec))
    assert _text(events) == "x"
    assert events[-1].cost == pytest.approx(0.00042)
    assert events[-1].input_tokens == 7


def test_openai_reasoning_content_ignored():
    rec = Recorder(_sse(
        {"choices": [{"delta": {"reasoning_content": "thinking..."}}]},
        {"choices": [{"delta": {"reasoning": "more", "content": "answer"}}]},
        "data: [DONE]\n\n",
    ))
    assert _text(_events(_openai(rec))) == "answer"


def test_openai_lines_split_across_network_chunks():
    body = _sse({"choices": [{"delta": {"content": "split"}}]}, "data: [DONE]\n\n")
    rec = Recorder(chunks=[body[:7], body[7:20], body[20:]])
    assert _text(_events(_openai(rec))) == "split"


def test_openai_mid_stream_error_chunk():
    rec = Recorder(_sse(
        {"choices": [{"delta": {"content": "partial"}}]},
        {"error": {"code": 502, "message": f"upstream failed for key {SECRET}"},
         "choices": [{"delta": {"content": ""}, "finish_reason": "error"}]},
        {"choices": [{"delta": {"content": "never"}}]},
    ))
    events = _events(_openai(rec))
    assert events[-1] == ProviderError("Provider error: 502")
    assert "never" not in _text(events)
    _assert_no_secret(events)


def test_openai_http_401_short_error_without_key():
    rec = Recorder(json.dumps({"error": {"message": f"Invalid key {SECRET}"}}), status=401)
    events = _events(_openai(rec))
    assert events == [ProviderError("HTTP 401 Unauthorized")]
    _assert_no_secret(events)


def test_openai_invalid_json_is_short_error():
    rec = Recorder("data: {not json\n\n")
    assert _events(_openai(rec)) == [ProviderError("Invalid response from provider")]


def test_openai_timeout_is_short_error():
    def handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    provider = OpenAICompatProvider(
        "https://example.invalid/v1", SECRET, send_include_usage=False,
        transport=httpx.MockTransport(handler),
    )
    assert _events(provider) == [ProviderError("Timeout")]


def test_provider_repr_hides_key():
    rec = Recorder()
    assert SECRET not in repr(_openai(rec))
    assert SECRET not in repr(_anthropic(rec))


# --- AnthropicProvider ---

def _anthropic_body(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


ANTHROPIC_OK = _anthropic_body(
    {"type": "message_start", "message": {"usage": {"input_tokens": 12, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hmm"}},
    {"type": "ping"},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hello"}},
    {"type": "some_future_event", "data": 1},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": " world"}},
    {"type": "content_block_stop", "index": 1},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}},
    {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 9}},
    {"type": "message_stop"},
)


def test_anthropic_event_sequence():
    rec = Recorder(ANTHROPIC_OK)
    events = _events(_anthropic(rec))
    assert _text(events) == "Hello world"
    assert "hmm" not in _text(events)
    usage = events[-1]
    assert isinstance(usage, Usage)
    assert (usage.input_tokens, usage.output_tokens, usage.cost) == (12, 9, None)


def test_anthropic_request_shape_and_headers():
    rec = Recorder(ANTHROPIC_OK)
    messages = [{"role": "system", "content": "From messages"}] + USER
    _events(_anthropic(rec), model="claude-x", messages=messages, system="Top level")
    request = rec.requests[0]
    assert request.headers["x-api-key"] == SECRET
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert "authorization" not in request.headers
    payload = rec.payload
    assert payload["model"] == "claude-x"
    assert payload["stream"] is True
    assert payload["max_tokens"] == 8192
    assert payload["system"] == "Top level\n\nFrom messages"
    assert payload["messages"] == USER


def test_anthropic_max_tokens_override_and_no_system():
    rec = Recorder(ANTHROPIC_OK)
    _events(_anthropic(rec, max_tokens_by_model={"claude-x": 32000}), model="claude-x")
    assert rec.payload["max_tokens"] == 32000
    assert "system" not in rec.payload


def test_anthropic_error_event():
    rec = Recorder(_anthropic_body(
        {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "part"}},
        {"type": "error", "error": {"type": "overloaded_error", "message": f"Overloaded {SECRET}"}},
    ))
    events = _events(_anthropic(rec))
    assert events[-1] == ProviderError("Provider error: overloaded_error")
    _assert_no_secret(events)


def test_anthropic_http_error():
    rec = Recorder(json.dumps({"type": "error", "error": {"type": "authentication_error"}}), status=401)
    assert _events(_anthropic(rec)) == [ProviderError("HTTP 401 Unauthorized")]


# --- safe errors and collect ---

def test_safe_error_message_never_contains_key():
    request = httpx.Request("POST", "https://example.invalid/v1", headers={"Authorization": f"Bearer {SECRET}"})
    response = httpx.Response(401, request=request, text=f"bad key {SECRET}")
    error = httpx.HTTPStatusError(f"401 for key {SECRET}", request=request, response=response)
    message = safe_error_message(error)
    assert message == "HTTP 401 Unauthorized"
    assert SECRET not in message
    assert safe_error_message(httpx.ReadTimeout("t", request=request)) == "Timeout"
    assert safe_error_message(httpx.ConnectError(f"cannot reach {SECRET}", request=request)) == "Connection error"


class FakeProvider:
    def __init__(self, events, delay=0.0):
        self.events = events
        self.delay = delay
        self.closed = False

    async def stream(self, model, messages, system=None, *, timeout):
        try:
            for event in self.events:
                await asyncio.sleep(self.delay)
                yield event
        finally:
            self.closed = True


def test_collect_joins_text_and_usage():
    usage = Usage(1, 2)
    provider = FakeProvider([Delta("a"), Delta("b"), usage])
    assert asyncio.run(collect(provider, "m", USER)) == ("ab", usage, None)
    assert provider.closed


def test_collect_error_drops_text():
    provider = FakeProvider([Delta("a"), ProviderError("HTTP 500"), Delta("never")])
    assert asyncio.run(collect(provider, "m", USER)) == (None, None, "HTTP 500")
    assert provider.closed


def test_collect_total_timeout_closes_stream():
    provider = FakeProvider([Delta("a")] * 100, delay=0.05)
    assert asyncio.run(collect(provider, "m", USER, timeout=0.2)) == (None, None, "Timeout")
    assert provider.closed


def test_collect_on_delta_receives_fragments_in_order():
    seen = []
    provider = FakeProvider([Delta("a"), Delta("b"), Usage(1, 2)])
    text, _usage, error = asyncio.run(collect(provider, "m", USER, on_delta=seen.append))
    assert (text, error) == ("ab", None)
    assert seen == ["a", "b"]


# --- cancellation on real adapters (MockTransport stream that blocks) ---

class _BlockingStream(httpx.AsyncByteStream):
    """Sends one chunk, then blocks like a slow model; records aclose()."""

    def __init__(self, first_chunk):
        self.first_chunk = first_chunk
        self.closed = False

    async def __aiter__(self):
        yield self.first_chunk.encode()
        await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


def _cancel_mid_stream(make_provider, first_chunk):
    body = _BlockingStream(first_chunk)

    def handler(request):
        return httpx.Response(200, stream=body, headers={"content-type": "text/event-stream"})

    provider = make_provider(httpx.MockTransport(handler))

    async def go():
        got_delta = asyncio.Event()
        seen = []

        def on_delta(text):
            seen.append(text)
            got_delta.set()

        task = asyncio.create_task(collect(provider, "m", USER, timeout=5.0, on_delta=on_delta))
        await asyncio.wait_for(got_delta.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return seen

    seen = asyncio.run(go())
    return seen, body


def test_openai_cancel_closes_response_stream():
    seen, body = _cancel_mid_stream(
        lambda transport: OpenAICompatProvider(
            "https://example.invalid/v1", SECRET, send_include_usage=False, transport=transport
        ),
        'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n',
    )
    assert seen == ["partial"]
    assert body.closed


def test_anthropic_cancel_closes_response_stream():
    seen, body = _cancel_mid_stream(
        lambda transport: AnthropicProvider(SECRET, transport=transport),
        'event: content_block_delta\n'
        'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"partial"}}\n\n',
    )
    assert seen == ["partial"]
    assert body.closed


def _sse_parser_closed_on_break(monkeypatch, module, provider, body):
    """The SSE parser must be closed when the adapter breaks out early."""
    from backend.providers import base

    closed = []

    async def tracking(response):
        try:
            async for item in base.iter_sse_events(response):
                yield item
        finally:
            closed.append(True)

    monkeypatch.setattr(module, "iter_sse_events", tracking)

    async def go():
        events = [e async for e in provider(Recorder(body)).stream("m", USER, timeout=5.0)]
        # Checked inside the loop: asyncio.run would finalize it later anyway
        return events, list(closed)

    return asyncio.run(go())


def test_openai_done_closes_sse_parser(monkeypatch):
    from backend.providers import openai_compat

    events, closed = _sse_parser_closed_on_break(
        monkeypatch, openai_compat, _openai,
        _sse({"choices": [{"delta": {"content": "hi"}}]}, "data: [DONE]\n\n",
             {"choices": [{"delta": {"content": "never"}}]}),
    )
    assert _text(events) == "hi"
    assert closed == [True]


def test_anthropic_message_stop_closes_sse_parser(monkeypatch):
    from backend.providers import anthropic

    events, closed = _sse_parser_closed_on_break(
        monkeypatch, anthropic, _anthropic,
        _sse({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}},
             {"type": "message_stop"},
             {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "never"}}),
    )
    assert _text(events) == "hi"
    assert closed == [True]


# --- usage seen before an error (stage 4) ---

def test_openai_usage_before_mid_stream_error_is_kept():
    rec = Recorder(_sse(
        {"choices": [{"delta": {"content": "partial"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 2, "cost": 0.001}},
        {"error": {"code": 502}},
    ))
    events = _events(_openai(rec))
    assert events[-2:] == [
        Usage(7, 2, 0.001, {"prompt_tokens": 7, "completion_tokens": 2, "cost": 0.001}),
        ProviderError("Provider error: 502"),
    ]
    text, usage, error = asyncio.run(collect(_openai(Recorder(rec.body)), "m", USER))
    assert text is None and error == "Provider error: 502"
    assert (usage.input_tokens, usage.output_tokens, usage.cost) == (7, 2, 0.001)


def test_openai_no_usage_before_error_yields_error_only():
    rec = Recorder(_sse({"choices": [{"delta": {"content": "x"}}]}, {"error": {"code": 500}}))
    events = _events(_openai(rec))
    assert not any(isinstance(e, Usage) for e in events)
    assert events[-1] == ProviderError("Provider error: 500")


def test_anthropic_usage_before_error_event_is_kept():
    rec = Recorder(_anthropic_body(
        {"type": "message_start", "message": {"usage": {"input_tokens": 3, "output_tokens": 1}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "part"}},
        {"type": "error", "error": {"type": "overloaded_error"}},
    ))
    events = _events(_anthropic(rec))
    assert events[-2:] == [
        Usage(3, 1, None, {"input_tokens": 3, "output_tokens": 1}),
        ProviderError("Provider error: overloaded_error"),
    ]
