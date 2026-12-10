"""Stage pipeline tests with mocked model calls (no real API calls)."""

import asyncio
import json

import httpx
import pytest

from backend import council, openrouter, storage
from backend.config import build_members


MEMBERS = build_members(["a/same", "b/other", "a/same"])
CHAIRMAN = {"provider": "openrouter", "model": "c/chair", "label": "chair"}


def _ranking_text(order):
    return "Evaluation...\n\nFINAL RANKING:\n" + "\n".join(
        f"{i}. Response {label}" for i, label in enumerate(order, start=1)
    )


class FakeModels:
    """Replaces the network layer; answers per call position."""

    def __init__(self, stage1_fail_positions=(), stage2_fail_positions=(), chairman_error=None):
        self.stage1_fail_positions = set(stage1_fail_positions)
        self.stage2_fail_positions = set(stage2_fail_positions)
        self.chairman_error = chairman_error
        self.parallel_calls = []

    async def query_models_parallel(self, models, messages):
        prompt = messages[-1]["content"]
        is_ranking = "FINAL RANKING:" in prompt
        self.parallel_calls.append((list(models), prompt))
        results = []
        for i, model in enumerate(models):
            if is_ranking:
                if i in self.stage2_fail_positions:
                    results.append((None, "HTTP 500 Internal Server Error"))
                else:
                    results.append(({"content": _ranking_text(["B", "A"])}, None))
            else:
                if i in self.stage1_fail_positions:
                    results.append((None, "Timeout"))
                else:
                    results.append(({"content": f"answer {i} from {model}"}, None))
        return results

    async def query_model_with_error(self, model, messages, timeout=120.0):
        if self.chairman_error:
            return None, self.chairman_error
        return {"content": f"synthesis by {model}"}, None

    async def query_model(self, model, messages, timeout=120.0):
        return {"content": "Test Title"}


@pytest.fixture
def fake(monkeypatch):
    def install(**kwargs):
        f = FakeModels(**kwargs)
        monkeypatch.setattr(council, "query_models_parallel", f.query_models_parallel)
        monkeypatch.setattr(council, "query_model_with_error", f.query_model_with_error)
        monkeypatch.setattr(council, "query_model", f.query_model)
        return f
    return install


def _run(user_query="Q?", members=MEMBERS):
    async def go():
        s1 = await council.stage1_collect_responses(user_query, members)
        s2, l2m = await council.stage2_collect_rankings(user_query, s1, members)
        agg = council.calculate_aggregate_rankings(s2, l2m)
        s3 = await council.stage3_synthesize_final(user_query, s1, s2, members, CHAIRMAN)
        return s1, s2, l2m, agg, s3
    return asyncio.run(go())


def test_same_model_twice_gives_separate_entries(fake):
    f = fake()
    s1, s2, l2m, agg, s3 = _run()

    assert [e["member_id"] for e in s1] == ["m1", "m2", "m3"]
    assert all(e["error"] is None for e in s1)
    # m1 and m3 share a model but got independent answers
    assert s1[0]["content"] == "answer 0 from a/same"
    assert s1[2]["content"] == "answer 2 from a/same"
    assert f.parallel_calls[0][0] == ["a/same", "b/other", "a/same"]

    assert l2m == {"A": "m1", "B": "m2", "C": "m3"}
    assert [e["member_id"] for e in s2] == ["m1", "m2", "m3"]
    assert all(e["parsed_ranking"] == ["B", "A"] for e in s2)
    assert agg == [
        {"member_id": "m2", "avg_position": 1.0, "votes": 3},
        {"member_id": "m1", "avg_position": 2.0, "votes": 3},
    ]
    assert s3 == {"member_id": "chairman", "content": "synthesis by c/chair", "error": None}


def test_one_member_failing_does_not_stop_others(fake):
    f = fake(stage1_fail_positions={1})
    s1, s2, l2m, agg, s3 = _run()

    assert s1[1] == {"member_id": "m2", "content": None, "error": "Timeout"}
    assert s1[0]["content"] and s1[2]["content"]

    # Only successful answers are labelled, in council order
    assert l2m == {"A": "m1", "B": "m3"}
    # Only members that answered stage 1 rank
    assert f.parallel_calls[1][0] == ["a/same", "a/same"]
    assert [e["member_id"] for e in s2] == ["m1", "m3"]
    # The failed member's answer is not in the ranking prompt
    assert "Response C:\n" not in f.parallel_calls[1][1]
    assert s3["error"] is None


def test_failed_ranker_has_error_and_empty_ranking(fake):
    fake(stage2_fail_positions={0})
    s1, s2, l2m, agg, s3 = _run()
    assert s2[0] == {
        "member_id": "m1",
        "content": None,
        "parsed_ranking": [],
        "error": "HTTP 500 Internal Server Error",
    }
    assert s2[1]["error"] is None
    assert all(entry["votes"] == 2 for entry in agg)


def test_chairman_failure_goes_to_error(fake):
    fake(chairman_error="HTTP 429 Too Many Requests")
    *_, s3 = _run()
    assert s3 == {"member_id": "chairman", "content": None, "error": "HTTP 429 Too Many Requests"}


def test_chairman_prompt_uses_member_labels(fake, monkeypatch):
    fake()
    seen = {}

    async def chairman_call(model, messages, timeout=120.0):
        seen["prompt"] = messages[-1]["content"]
        return {"content": "ok"}, None

    monkeypatch.setattr(council, "query_model_with_error", chairman_call)
    _run()
    assert "Model: same\n" in seen["prompt"]
    assert "Model: same #2\n" in seen["prompt"]
    assert "Model: a/same" not in seen["prompt"]


def test_all_stage1_fail_gives_empty_stage2(fake):
    fake(stage1_fail_positions={0, 1, 2})

    async def go():
        s1 = await council.stage1_collect_responses("Q?", MEMBERS)
        return s1, await council.stage2_collect_rankings("Q?", s1, MEMBERS)

    s1, (s2, l2m) = asyncio.run(go())
    assert all(e["content"] is None for e in s1)
    assert s2 == [] and l2m == {}


# --- openrouter helpers ---

def test_parallel_results_by_position_with_duplicates(monkeypatch):
    calls = []

    async def fake_query(model, messages, timeout=120.0):
        calls.append(model)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return {"content": f"{model}-{len(calls)}"}, None

    monkeypatch.setattr(openrouter, "query_model_with_error", fake_query)
    results = asyncio.run(openrouter.query_models_parallel(["x/a", "x/a", "x/a"], []))
    assert len(results) == 3
    assert results[0][0]["content"] == "x/a-1"
    assert results[1] == (None, "RuntimeError")
    assert results[2][0]["content"] == "x/a-3"


def test_safe_error_message_never_contains_key():
    secret = "sk-or-secret-value"
    request = httpx.Request("POST", "https://example.invalid/v1", headers={"Authorization": f"Bearer {secret}"})
    response = httpx.Response(401, request=request, text=f"bad key {secret}")
    error = httpx.HTTPStatusError(f"401 for key {secret}", request=request, response=response)
    message = openrouter.safe_error_message(error)
    assert message == "HTTP 401 Unauthorized"
    assert secret not in message
    assert openrouter.safe_error_message(httpx.ReadTimeout("t", request=request)) == "Timeout"


def test_query_model_with_error_on_mock_transport(monkeypatch):
    """Provider behaviour with a mocked transport: no network access."""
    def handler(request):
        assert request.headers["Authorization"].startswith("Bearer ")
        if json.loads(request.content)["model"] == "bad/model":
            return httpx.Response(503, json={"error": "down"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        openrouter.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    results = asyncio.run(openrouter.query_models_parallel(["good/model", "bad/model"], [{"role": "user", "content": "x"}]))
    assert results[0] == ({"content": "hi", "reasoning_details": None}, None)
    assert results[1] == (None, "HTTP 503 Service Unavailable")


# --- SSE endpoint + persistence ---

def _read_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.fixture
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main

    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "COUNCIL_MEMBERS", MEMBERS)
    monkeypatch.setattr(main, "CHAIRMAN", CHAIRMAN)
    return TestClient(main.app)


def test_stream_persists_metadata(fake, client):
    fake(stage1_fail_positions={1})
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message/stream", json={"content": "Q?"})
    events = _read_events(response)
    types = [e["type"] for e in events]
    assert types == [
        "stage1_start", "stage1_complete", "stage2_start", "stage2_complete",
        "stage3_start", "stage3_complete", "title_complete", "complete",
    ]
    assert events[1]["metadata"]["council"] == {"members": MEMBERS, "chairman": CHAIRMAN}
    assert events[3]["metadata"]["label_to_member"] == {"A": "m1", "B": "m3"}

    saved = client.get(f"/api/conversations/{conv['id']}").json()
    message = saved["messages"][1]
    assert list(message) == [
        "role", "council", "stage1", "stage2", "stage3", "label_to_member", "aggregate_rankings",
    ]
    assert message["label_to_member"] == {"A": "m1", "B": "m3"}
    assert message["aggregate_rankings"] == events[3]["metadata"]["aggregate_rankings"]
    assert message["stage1"][1]["error"] == "Timeout"
    assert saved["title"] == "Test Title"


def test_stream_all_members_fail_finishes_cleanly(fake, client):
    fake(stage1_fail_positions={0, 1, 2})
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message/stream", json={"content": "Q?"})
    events = _read_events(response)
    assert events[-1]["type"] == "complete"
    assert "error" not in [e["type"] for e in events]

    message = client.get(f"/api/conversations/{conv['id']}").json()["messages"][1]
    assert message["stage2"] == []
    assert message["label_to_member"] == {}
    assert message["aggregate_rankings"] == []
    assert message["stage3"]["content"] is None
    assert message["stage3"]["error"]


def test_non_streaming_endpoint_removed(client):
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message", json={"content": "Q?"})
    assert response.status_code in (404, 405)
