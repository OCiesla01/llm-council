"""Stage pipeline tests with mocked model calls (no real API calls)."""

import asyncio
import json
import random

import httpx
import pytest

from backend import council, storage
from backend.config import build_members


MEMBERS = build_members(["a/same", "b/other", "a/same"])
CHAIRMAN = {"provider": "c", "model": "c/chair", "label": "chair"}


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
        self.systems = []
        self.single_systems = []
        self.chairman_prompts = []

    async def query_members_parallel(self, members, messages, *, stage=None, emit=None, key_mode=None,
                                     system=None, systems=None):
        # One entry per call: the per-member systems, or the shared one for every member
        self.systems.append(list(systems) if systems is not None else [system] * len(members))
        prompt = messages[-1]["content"]
        is_ranking = "FINAL RANKING:" in prompt
        models = [m["model"] for m in members]
        self.parallel_calls.append((models, prompt))
        results = []
        for i, model in enumerate(models):
            if is_ranking:
                if i in self.stage2_fail_positions:
                    results.append((None, "HTTP 500 Internal Server Error"))
                else:
                    results.append((_ranking_text(["B", "A"]), None))
            else:
                if i in self.stage1_fail_positions:
                    results.append((None, "Timeout"))
                else:
                    results.append((f"answer {i} from {model}", None))
        return results

    async def query_member(self, member, messages, timeout=None, *, stage=None, emit=None, on_usage=None,
                           key_mode=None, system=None):
        self.single_systems.append(system)
        # Single calls: the chairman and the title model
        if "Generate a very short title" in messages[-1]["content"]:
            return "Test Title", None
        self.chairman_prompts.append(messages[-1]["content"])
        if self.chairman_error:
            return None, self.chairman_error
        return f"synthesis by {member['model']}", None


@pytest.fixture
def fake(monkeypatch):
    def install(**kwargs):
        f = FakeModels(**kwargs)
        monkeypatch.setattr(council, "query_members_parallel", f.query_members_parallel)
        monkeypatch.setattr(council, "query_member", f.query_member)
        return f
    return install


def _run(user_query="Q?", members=MEMBERS):
    async def go():
        s1 = await council.stage1_collect_responses(user_query, members)
        s2, l2m = await council.stage2_collect_rankings(user_query, s1, members, rng=random.Random(7))
        agg = council.calculate_aggregate_rankings(s2, l2m)
        s3 = await council.stage3_synthesize_final(
            user_query, s1, s2, members, CHAIRMAN, label_to_member=l2m, aggregate_rankings=agg
        )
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

    # Labels are assigned after a shuffle; every answer gets one
    assert sorted(l2m) == ["A", "B", "C"]
    assert sorted(l2m.values()) == ["m1", "m2", "m3"]
    # Rankers stay in council order
    assert [e["member_id"] for e in s2] == ["m1", "m2", "m3"]
    assert all(e["parsed_ranking"] == ["B", "A"] for e in s2)
    assert agg == [
        {"member_id": l2m["B"], "avg_position": 1.0, "votes": 3},
        {"member_id": l2m["A"], "avg_position": 2.0, "votes": 3},
    ]
    assert s3 == {"member_id": "chairman", "content": "synthesis by c/chair", "error": None}


def test_one_member_failing_does_not_stop_others(fake):
    f = fake(stage1_fail_positions={1})
    s1, s2, l2m, agg, s3 = _run()

    assert s1[1] == {"member_id": "m2", "content": None, "error": "Timeout"}
    assert s1[0]["content"] and s1[2]["content"]

    # Only successful answers are labelled
    assert sorted(l2m) == ["A", "B"]
    assert sorted(l2m.values()) == ["m1", "m3"]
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

    async def chairman_call(member, messages, timeout=None, *, stage=None, emit=None, key_mode=None, system=None):
        seen["prompt"] = messages[-1]["content"]
        return "ok", None

    monkeypatch.setattr(council, "query_member", chairman_call)
    _run()
    # Stage 2 rankers are listed by member label
    assert "Model: same\nRanking:" in seen["prompt"]
    assert "Model: same #2\nRanking:" in seen["prompt"]
    assert "a/same" not in seen["prompt"].split("STAGE 2")[1]


def _capture_chairman(monkeypatch):
    seen = {}

    async def chairman_call(member, messages, timeout=None, *, stage=None, emit=None, key_mode=None,
                            system=None):
        seen["prompt"] = messages[-1]["content"]
        return "ok", None

    monkeypatch.setattr(council, "query_member", chairman_call)
    return seen


def test_chairman_prompt_maps_letters_and_has_aggregate(fake, monkeypatch):
    fake()
    seen = _capture_chairman(monkeypatch)
    s1, s2, l2m, agg, _s3 = _run()
    prompt = seen["prompt"]
    labels = {m["id"]: m["label"] for m in MEMBERS}
    content = {e["member_id"]: e["content"] for e in s1}

    # Answers as "Response <letter> (<label>):", in letter order, each once
    stage1 = prompt.split("STAGE 1 - Individual Responses:\n")[1].split("\n\nSTAGE 2")[0]
    assert stage1 == "\n\n".join(
        f"Response {letter} ({labels[l2m[letter]]}):\n{content[l2m[letter]]}"
        for letter in ["A", "B", "C"]
    )
    assert "Model: " not in stage1

    # Compact aggregate block from calculate_aggregate_rankings (every ranker: B, A)
    stage2 = prompt.split("STAGE 2 - Peer Rankings:\n")[1]
    expected_block = (
        "Aggregate peer ranking (best first):\n"
        f"1. Response B ({labels[l2m['B']]}) - avg position 1, 3 votes\n"
        f"2. Response A ({labels[l2m['A']]}) - avg position 2, 3 votes\n\n"
    )
    assert stage2.startswith(expected_block)
    assert prompt.count("Aggregate peer ranking") == 1

    # Stage 2 evaluations unchanged and once each
    assert prompt.count("Model: ") == len(s2)
    assert prompt.count("FINAL RANKING:") == len(s2)
    for entry in s1:
        assert prompt.count(entry["content"]) == 1


def test_chairman_aggregate_computed_when_not_passed(fake, monkeypatch):
    fake()
    seen = _capture_chairman(monkeypatch)

    async def go():
        s1 = await council.stage1_collect_responses("Q?", MEMBERS)
        s2, l2m = await council.stage2_collect_rankings("Q?", s1, MEMBERS, rng=random.Random(7))
        await council.stage3_synthesize_final("Q?", s1, s2, MEMBERS, CHAIRMAN, label_to_member=l2m)
        return l2m

    l2m = asyncio.run(go())
    assert f"1. Response B ({MEMBERS[int(l2m['B'][1:]) - 1]['label']}) - avg position 1, 3 votes" in seen["prompt"]


def test_chairman_prompt_when_stage2_skipped_keeps_label_format(fake, monkeypatch):
    fake(stage1_fail_positions={1, 2})
    seen = _capture_chairman(monkeypatch)
    s1, s2, l2m, agg, _s3 = _run()
    assert s2 == [] and l2m == {} and agg == []
    prompt = seen["prompt"]
    stage1 = prompt.split("STAGE 1 - Individual Responses:\n")[1].split("\n\nSTAGE 2")[0]
    assert stage1 == "Model: same\nResponse: answer 0 from a/same"
    assert "Response A" not in prompt
    assert "Aggregate peer ranking" not in prompt


def test_stage2_prompt_reveals_no_member_identity(fake, monkeypatch):
    f = fake()
    _capture_chairman(monkeypatch)
    _run()
    ranking_prompt = f.parallel_calls[1][1]
    # The fake answers do not contain the labels themselves, so any label is a leak
    for member in MEMBERS:
        assert f"({member['label']})" not in ranking_prompt
        assert f"Model: {member['label']}" not in ranking_prompt
    assert "Aggregate peer ranking" not in ranking_prompt


def test_stage1_sends_answer_length_instruction(fake):
    f = fake()

    async def go(**kwargs):
        await council.stage1_collect_responses("Q?", MEMBERS, **kwargs)

    asyncio.run(go(answer_length="off"))
    asyncio.run(go(answer_length="tight"))
    asyncio.run(go())  # no setting given: default (normal)
    n = len(MEMBERS)
    assert f.systems == [
        [None] * n, [council.STAGE1_TIGHT_INSTRUCTION] * n, [council.STAGE1_NORMAL_INSTRUCTION] * n
    ]


def test_stage2_prompt_asks_for_short_unbiased_evaluations():
    s1 = [
        {"member_id": "m1", "content": "one", "error": None},
        {"member_id": "m2", "content": "two", "error": None},
    ]
    _rankers, _l2m, messages = council.build_stage2_plan("Q?", s1, MEMBERS, random.Random(1))
    prompt = messages[0]["content"]
    assert "in 1-3 sentences: its main strength, its main flaw, and any factual error" in prompt
    assert "Judge correctness and usefulness; do not reward length or style." in prompt
    # The strict ranking format is unchanged
    assert 'Start with the line "FINAL RANKING:" (all caps, with colon)' in prompt
    assert '(e.g., "1. Response A")' in prompt
    assert "FINAL RANKING:\n1. Response C\n2. Response A\n3. Response B" in prompt
    # A reply following the prompt's own example still parses
    example = prompt.split("Example of the correct format for your ENTIRE response:")[1]
    assert council.parse_ranking_from_text(example) == ["C", "A", "B"]


def test_chairman_prompt_content(fake, monkeypatch):
    f = fake()
    seen = {}

    async def chairman_call(member, messages, timeout=None, *, stage=None, emit=None, key_mode=None,
                            system=None):
        seen["prompt"] = messages[-1]["content"]
        seen["system"] = system
        return "ok", None

    monkeypatch.setattr(council, "query_member", chairman_call)
    s1, s2, *_ = _run(user_query="Why is the sky blue?")
    prompt = seen["prompt"]
    assert "Original Question: Why is the sky blue?" in prompt
    assert (
        "Write the final answer for the user directly; no preamble about the council process "
        "unless it matters. Answer in the language of the question."
    ) in prompt
    # Every Stage 1 answer and every Stage 2 evaluation appears exactly once
    # (the fake rankers all return the same text)
    for entry in s1:
        assert prompt.count(entry["content"]) == 1
    assert prompt.count(s2[0]["content"]) == len(s2)
    assert prompt.count("FINAL RANKING:") == len(s2)
    # Stage 3 gets no conciseness system instruction
    assert seen["system"] is None


def test_all_stage1_fail_gives_empty_stage2(fake):
    fake(stage1_fail_positions={0, 1, 2})

    async def go():
        s1 = await council.stage1_collect_responses("Q?", MEMBERS)
        return s1, await council.stage2_collect_rankings("Q?", s1, MEMBERS)

    s1, (s2, l2m) = asyncio.run(go())
    assert all(e["content"] is None for e in s1)
    assert s2 == [] and l2m == {}


# --- member calls through the provider registry ---

def test_parallel_results_by_position_with_duplicates(monkeypatch):
    calls = []

    async def fake_query(member, messages, timeout=None, *, stage=None, emit=None, key_mode=None, system=None):
        calls.append(member["model"])
        if len(calls) == 2:
            raise RuntimeError("boom")
        return f"{member['model']}-{len(calls)}", None

    monkeypatch.setattr(council, "query_member", fake_query)
    members = build_members(["x/a", "x/a", "x/a"])
    results = asyncio.run(council.query_members_parallel(members, []))
    assert len(results) == 3
    assert results[0] == ("x/a-1", None)
    assert results[1] == (None, "RuntimeError")
    assert results[2] == ("x/a-3", None)


def test_query_members_through_registry_with_mock_transport(monkeypatch):
    """Registry + collect + adapter with a mocked transport: no network access."""
    from backend.providers.openai_compat import OpenAICompatProvider

    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-key"
        model = json.loads(request.content)["model"]
        if model == "bad/model":
            return httpx.Response(503, json={"error": "down"})
        body = (
            'data: {"choices":[{"delta":{"content":"h"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"i"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    seen = []

    def fake_get_provider(member, key_mode=None):
        seen.append(member["model"])
        provider = OpenAICompatProvider(
            "https://example.invalid/v1", "test-key",
            send_include_usage=False, transport=httpx.MockTransport(handler),
        )
        return provider, member["model"], None

    monkeypatch.setattr(council, "get_provider", fake_get_provider)
    members = build_members(["good/model", "bad/model"])
    results = asyncio.run(council.query_members_parallel(members, [{"role": "user", "content": "x"}]))
    assert results == [("hi", None), (None, "HTTP 503 Service Unavailable")]
    assert seen == ["good/model", "bad/model"]


def test_query_member_without_key_makes_no_call(monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "KEY_MODE", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    async def must_not_run(*args, **kwargs):
        raise AssertionError("no call expected")

    monkeypatch.setattr(council, "collect", must_not_run)
    member = build_members(["openai/gpt-x"])[0]
    assert asyncio.run(council.query_member(member, [])) == (None, "No API key for openrouter")


# --- SSE endpoint + persistence ---

def _read_events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.fixture
def client(monkeypatch, tmp_path, default_council):
    from fastapi.testclient import TestClient
    from backend import main

    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    default_council(MEMBERS, CHAIRMAN)
    return TestClient(main.app)


def test_stream_persists_metadata(fake, client):
    f = fake(stage1_fail_positions={1})
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message/stream", json={"content": "Q?"})
    events = _read_events(response)
    # title_complete may come at any point after stage1_start
    types = [e["type"] for e in events if e["type"] != "title_complete"]
    assert types == [
        "stage1_start", "stage1_complete", "stage2_start", "stage2_complete",
        "stage3_start", "stage3_complete", "complete",
    ]
    assert [e["type"] for e in events].count("title_complete") == 1
    by_type = {e["type"]: e for e in events}
    # The snapshot adds persona_id and persona (stage 6) to every member
    assert by_type["stage1_complete"]["metadata"]["council"] == {
        "members": [{**m, "persona_id": None, "persona": None} for m in MEMBERS], "chairman": CHAIRMAN,
    }
    label_to_member = by_type["stage2_complete"]["metadata"]["label_to_member"]
    assert sorted(label_to_member.values()) == ["m1", "m3"]

    saved = client.get(f"/api/conversations/{conv['id']}").json()
    message = saved["messages"][1]
    assert list(message) == [
        "role", "status", "error", "council", "stage1", "stage2", "stage2_skipped",
        "stage3", "label_to_member", "aggregate_rankings", "usage", "created_at",
    ]
    assert message["status"] == "complete" and message["error"] is None
    assert message["stage2_skipped"] is False
    assert message["label_to_member"] == label_to_member
    assert message["aggregate_rankings"] == by_type["stage2_complete"]["metadata"]["aggregate_rankings"]
    assert message["stage1"][1]["error"] == "Timeout"
    assert saved["title"] == "Test Title"

    # run.py passes the Stage 2 mapping and aggregate to the chairman
    (prompt,) = f.chairman_prompts
    for letter, member_id in label_to_member.items():
        label = next(m["label"] for m in MEMBERS if m["id"] == member_id)
        assert f"Response {letter} ({label}):\n" in prompt
    assert "Aggregate peer ranking (best first):\n1. Response B" in prompt


def test_stream_all_members_fail_finishes_cleanly(fake, client):
    fake(stage1_fail_positions={0, 1, 2})
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message/stream", json={"content": "Q?"})
    events = _read_events(response)
    assert events[-1]["type"] == "complete"
    assert "error" not in [e["type"] for e in events]

    message = client.get(f"/api/conversations/{conv['id']}").json()["messages"][1]
    assert message["status"] == "complete"
    assert message["stage2"] == []
    assert message["stage2_skipped"] is True
    assert message["label_to_member"] == {}
    assert message["aggregate_rankings"] == []
    assert message["stage3"]["content"] is None
    assert message["stage3"]["error"]


def test_non_streaming_endpoint_removed(client):
    conv = client.post("/api/conversations", json={}).json()
    response = client.post(f"/api/conversations/{conv['id']}/message", json={"content": "Q?"})
    assert response.status_code in (404, 405)
