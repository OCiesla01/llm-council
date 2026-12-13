"""CouncilRun, SSE contract, Stop/cancel and persistence (fake providers only, no network)."""

import asyncio
import json
import os
import random
from datetime import datetime

import httpx
import pytest

from backend import council, direct_models, pricing, run as run_module, settings, storage
from backend.config import build_members
from backend.providers import Delta, ProviderError, Usage, call_target
from backend.run import ACTIVE_RUNS, CouncilRun

MEMBERS = build_members(["p/a", "p/b", "p/c"])
CHAIRMAN = {"provider": "p", "model": "p/chair", "label": "chair"}
MODEL_OF = {**{m["id"]: m["model"] for m in MEMBERS}, "chairman": CHAIRMAN["model"]}


def record(member_id, stage, model=None, tokens=(3, 5), cost=0.01, source="provider"):
    """Expected usage record (fake provider: 3 in, 5 out, cost 0.01 reported)."""
    return {
        "member_id": member_id,
        "stage": stage,
        "provider": "openrouter",
        "model": model or MODEL_OF[member_id],
        "input_tokens": tokens[0],
        "output_tokens": tokens[1],
        "cost_usd": cost,
        "cost_source": source,
    }


def unknown(member_id, stage, model=None):
    return record(member_id, stage, model, tokens=(None, None), cost=None, source="unknown")


def kind_of(messages):
    """Which call a request is, from its last message."""
    last = messages[-1]["content"]
    if "Generate a very short title" in last:
        return "title"
    if "evaluating different responses" in last:
        return "rank"
    if "Chairman of an LLM Council" in last:
        return "chair"
    return "answer"


class Fakes:
    """
    Fake provider registry. Every call streams two text fragments and a usage.

    fail: {(kind, model)} -> ProviderError instead of text
    hang: {(kind, model)} -> one fragment, then waits forever (until cancelled)
    """

    def __init__(self, fail=(), hang=(), cost=0.01):
        self.fail = set(fail)
        self.hang = set(hang)
        self.cost = cost
        self.calls = []
        self.systems = []
        self.opened = []
        self.closed = []

    def get_provider(self, member, key_mode=None):
        return FakeProvider(self), member["model"], None

    def text_for(self, kind, model):
        if kind == "answer":
            return f"answer from {model}"
        if kind == "rank":
            return "Evaluation of both.\n\nFINAL RANKING:\n1. Response B\n2. Response A"
        if kind == "chair":
            return f"final by {model}"
        return "Test Title"

    def systems_of(self, kind):
        return [system for k, system in self.systems if k == kind]

    def calls_of(self, kind):
        return [(model, messages) for k, model, messages in self.calls if k == kind]


class FakeProvider:
    def __init__(self, fakes):
        self.fakes = fakes

    async def stream(self, model, messages, system=None, *, timeout):
        fakes = self.fakes
        kind = kind_of(messages)
        key = (kind, model)
        fakes.calls.append((kind, model, messages))
        fakes.systems.append((kind, system))
        fakes.opened.append(key)
        try:
            await asyncio.sleep(0)
            if key in fakes.fail:
                yield ProviderError("HTTP 500 Internal Server Error")
                return
            text = fakes.text_for(kind, model)
            half = len(text) // 2
            yield Delta(text[:half])
            if key in fakes.hang:
                await asyncio.Event().wait()
            await asyncio.sleep(0)
            yield Delta(text[half:])
            yield Usage(3, 5, cost=fakes.cost, raw={"secret_raw": True})
        finally:
            fakes.closed.append(key)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Storage in tmp_path, fake providers, and a counter of assistant saves."""
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    saves = []
    real_add = storage.add_assistant_message

    def counting_add(conversation_id, message, *args):
        saves.append(message)
        real_add(conversation_id, message, *args)

    monkeypatch.setattr(storage, "add_assistant_message", counting_add)

    def install(**kwargs):
        fakes = Fakes(**kwargs)
        monkeypatch.setattr(council, "get_provider", fakes.get_provider)
        return fakes

    ACTIVE_RUNS.clear()
    yield install, saves
    ACTIVE_RUNS.clear()


def new_conversation(conversation_id="c1", question="Q?"):
    storage.create_conversation(conversation_id)
    storage.add_user_message(conversation_id, question)


def make_run(conversation_id="c1", question="Q?", **kwargs):
    kwargs.setdefault("rng", random.Random(3))
    return CouncilRun(conversation_id, question, MEMBERS, CHAIRMAN, **kwargs)


async def drain(run):
    events = []
    while True:
        event = await run.events.get()
        if event is None:
            return events
        events.append(event)


def run_to_end(**kwargs):
    async def go():
        run = make_run(**kwargs)
        run.start()
        events = await drain(run)
        await run.wait_closed()
        return run, events
    return asyncio.run(go())


def run_until(predicate, **kwargs):
    """Start a run, read events until predicate(seen events) holds, then Stop."""
    async def go():
        run = make_run(**kwargs)
        run.start()
        seen = []
        while not predicate(seen):
            event = await asyncio.wait_for(run.events.get(), 5)
            assert event is not None, "run ended before the stop point"
            seen.append(event)
        run.stop()
        run.stop()  # second stop is a no-op
        await asyncio.wait_for(run.wait_closed(), 5)
        rest = []
        while not run.events.empty():
            rest.append(run.events.get_nowait())
        return run, seen, rest
    return asyncio.run(go())


def has(seen, type_, stage=None, member_id=None):
    return any(
        e["type"] == type_
        and (stage is None or e.get("stage") == stage)
        and (member_id is None or e.get("member_id") == member_id)
        for e in seen
    )


def saved_messages(conversation_id="c1"):
    with open(storage.get_conversation_path(conversation_id)) as f:
        return json.load(f)["messages"]


# --- Stop / cancel ---

def test_stop_during_stage1_saves_partial_once_and_closes_streams(env):
    install, saves = env
    fakes = install(fail={("answer", "p/b")}, hang={("answer", "p/a")})
    new_conversation()

    def ready(seen):
        return (
            has(seen, "member_delta", 1, "m1")
            and has(seen, "member_error", 1, "m2")
            and has(seen, "member_complete", 1, "m3")
        )

    run, seen, rest = run_until(ready)

    assert run.status == "cancelled"
    assert len(saves) == 1
    # Every stream that was opened was closed
    assert sorted(fakes.opened) == sorted(fakes.closed)
    # Only the sentinel follows: no terminal event after a Stop
    assert rest == [None]

    message = saved_messages()[1]
    assert message["status"] == "cancelled"
    assert message["error"] is None
    assert message["stage1"] == [
        {"member_id": "m1", "content": "answer ", "error": "Cancelled"},
        {"member_id": "m2", "content": None, "error": "HTTP 500 Internal Server Error"},
        {"member_id": "m3", "content": "answer from p/c", "error": None},
    ]
    assert message["stage2"] == []
    assert message["stage2_skipped"] is False
    assert message["label_to_member"] == {}
    assert message["aggregate_rankings"] == []
    assert message["stage3"] == {"member_id": "chairman", "content": None, "error": "Cancelled"}
    assert message["council"] == {"members": MEMBERS, "chairman": CHAIRMAN}

    # Stop after the run has closed changes nothing
    run.stop()
    assert len(saves) == 1
    assert ACTIVE_RUNS == {}


def test_stop_during_stage2_keeps_finished_rankings(env):
    install, saves = env
    fakes = install(hang={("rank", "p/c")})
    new_conversation()

    def ready(seen):
        return (
            has(seen, "member_complete", 2, "m1")
            and has(seen, "member_complete", 2, "m2")
            and has(seen, "member_delta", 2, "m3")
        )

    run, seen, rest = run_until(ready)
    assert len(saves) == 1
    assert sorted(fakes.opened) == sorted(fakes.closed)

    message = saved_messages()[1]
    assert message["status"] == "cancelled"
    assert [e["error"] for e in message["stage1"]] == [None, None, None]
    stage2 = message["stage2"]
    assert [e["member_id"] for e in stage2] == ["m1", "m2", "m3"]
    assert stage2[0]["parsed_ranking"] == ["B", "A"]
    # In flight: partial text kept, never parsed
    assert stage2[2]["error"] == "Cancelled"
    assert stage2[2]["content"] and "FINAL RANKING" not in stage2[2]["content"]
    assert stage2[2]["parsed_ranking"] == []
    assert list(stage2[2]) == ["member_id", "content", "parsed_ranking", "error"]

    l2m = message["label_to_member"]
    assert sorted(l2m.values()) == ["m1", "m2", "m3"]
    # Aggregate from the two finished rankers only
    assert message["aggregate_rankings"] == [
        {"member_id": l2m["B"], "avg_position": 1.0, "votes": 2},
        {"member_id": l2m["A"], "avg_position": 2.0, "votes": 2},
    ]
    assert message["stage3"] == {"member_id": "chairman", "content": None, "error": "Cancelled"}


def test_stop_during_stage3_keeps_partial_synthesis(env):
    install, saves = env
    install(hang={("chair", "p/chair")})
    new_conversation()

    run, seen, rest = run_until(lambda seen: has(seen, "member_delta", 3, "chairman"))
    message = saved_messages()[1]
    assert message["status"] == "cancelled"
    assert message["stage3"] == {"member_id": "chairman", "content": "final by", "error": "Cancelled"}
    assert len(message["stage2"]) == 3
    assert len(saves) == 1


def test_stop_before_the_task_runs_still_saves_once(env):
    install, saves = env
    fakes = install()
    new_conversation()

    async def go():
        run = make_run()
        run.start()
        run.stop()
        await asyncio.wait_for(run.wait_closed(), 5)
        return run

    run = asyncio.run(go())
    assert run.status == "cancelled"
    assert fakes.calls == []
    assert len(saves) == 1
    assert [e["error"] for e in saves[0]["stage1"]] == ["Cancelled"] * 3


def test_stop_after_completion_is_a_no_op(env):
    install, saves = env
    install()
    new_conversation()
    run, events = run_to_end()
    run.stop()
    run.stop()
    assert run.status == "complete"
    assert len(saves) == 1


# --- event contract ---

def test_event_order_and_member_events(env):
    install, saves = env
    install()
    new_conversation()
    run, events = run_to_end(generate_title=True)
    types = [e["type"] for e in events]

    assert types[0] == "stage1_start"
    assert types[-1] == "complete"
    # The terminal event carries the saved usage
    assert events[-1] == {"type": "complete", "status": "complete", "usage": saves[0]["usage"]}
    assert len(events[-1]["usage"]) == 3 + 3 + 1 + 1
    assert types.count("title_complete") == 1
    assert events[types.index("title_complete")]["data"] == {"title": "Test Title"}

    stage_events = [t for t in types if not t.startswith("member_") and t != "title_complete"]
    assert stage_events == [
        "stage1_start", "stage1_complete", "stage2_start", "stage2_complete",
        "stage3_start", "stage3_complete", "complete",
    ]

    def member_events_between(start, end):
        i, j = types.index(start), types.index(end)
        return [e for e in events[i + 1:j] if e["type"].startswith("member_")]

    s1 = member_events_between("stage1_start", "stage1_complete")
    s2 = member_events_between("stage2_start", "stage2_complete")
    s3 = member_events_between("stage3_start", "stage3_complete")
    assert {e["stage"] for e in s1} == {1}
    assert {e["stage"] for e in s2} == {2}
    assert {e["stage"] for e in s3} == {3} and {e["member_id"] for e in s3} == {"chairman"}

    # Stage 1 fragments interleave between members
    deltas = [e["member_id"] for e in s1 if e["type"] == "member_delta"]
    assert deltas[:3] == ["m1", "m2", "m3"]
    text = "".join(e["text"] for e in s1 if e["type"] == "member_delta" and e["member_id"] == "m2")
    assert text == "answer from p/b"

    completes = [e for e in events if e["type"] == "member_complete"]
    assert len(completes) == 3 + 3 + 1
    # Usage is the record (tokens and cost), never the raw provider object
    assert all(e["usage"] == record(e["member_id"], e["stage"]) for e in completes)
    title_event = events[types.index("title_complete")]
    assert title_event["usage"] == record("title", "title", council.TITLE_MODEL["model"])

    by_type = {e["type"]: e for e in events}
    assert by_type["stage1_start"]["metadata"] == {"council": {"members": MEMBERS, "chairman": CHAIRMAN}}
    l2m = by_type["stage2_start"]["metadata"]["label_to_member"]
    assert by_type["stage2_complete"]["metadata"]["label_to_member"] == l2m
    assert by_type["stage2_complete"]["metadata"]["skipped"] is False
    assert by_type["stage3_complete"]["data"] == {
        "member_id": "chairman", "content": "final by p/chair", "error": None,
    }

    conversation = storage.get_conversation("c1")
    assert conversation["title"] == "Test Title"
    message = conversation["messages"][1]
    assert list(message) == [
        "role", "status", "error", "council", "stage1", "stage2", "stage2_skipped",
        "stage3", "label_to_member", "aggregate_rankings", "usage", "created_at",
    ]
    assert message["status"] == "complete"
    # Every call, in stage and council order, then the title
    assert message["usage"] == (
        [record(m, 1) for m in ("m1", "m2", "m3")]
        + [record(m, 2) for m in ("m1", "m2", "m3")]
        + [record("chairman", 3), record("title", "title", council.TITLE_MODEL["model"])]
    )
    assert datetime.fromisoformat(message["created_at"]).tzinfo is not None
    assert message["stage1"] == by_type["stage1_complete"]["data"]
    assert message["stage2"] == by_type["stage2_complete"]["data"]
    assert message["aggregate_rankings"] == by_type["stage2_complete"]["metadata"]["aggregate_rankings"]
    assert len(saves) == 1


def test_member_error_event(env):
    install, saves = env
    install(fail={("answer", "p/b")})
    new_conversation()
    run, events = run_to_end()
    errors = [e for e in events if e["type"] == "member_error"]
    assert errors == [{
        "type": "member_error", "stage": 1, "member_id": "m2",
        "message": "HTTP 500 Internal Server Error",
        "usage": unknown("m2", 1),
    }]
    # The failed call is still recorded (usage unknown)
    assert [r["member_id"] for r in saves[0]["usage"] if r["stage"] == 1] == ["m1", "m2", "m3"]
    assert saves[0]["usage"][1] == unknown("m2", 1)
    # The failed member neither ranks nor is ranked
    assert [e["member_id"] for e in saves[0]["stage2"]] == ["m1", "m3"]
    assert sorted(saves[0]["label_to_member"].values()) == ["m1", "m3"]


def test_stage2_skipped_with_one_answer(env):
    install, saves = env
    fakes = install(fail={("answer", "p/a"), ("answer", "p/b")})
    new_conversation()
    run, events = run_to_end()
    types = [e["type"] for e in events]

    assert "stage2_start" not in types
    stage2_complete = next(e for e in events if e["type"] == "stage2_complete")
    assert stage2_complete["data"] == []
    assert stage2_complete["metadata"] == {
        "label_to_member": {}, "aggregate_rankings": [], "skipped": True,
    }
    assert fakes.calls_of("rank") == []
    # The chairman works with the one answer
    assert len(fakes.calls_of("chair")) == 1
    assert types[-1] == "complete"

    message = saves[0]
    assert message["status"] == "complete"
    assert message["stage2"] == [] and message["stage2_skipped"] is True
    assert message["stage3"]["content"] == "final by p/chair"


def test_all_members_fail_no_chairman_call(env):
    install, saves = env
    fakes = install(fail={("answer", m["model"]) for m in MEMBERS})
    new_conversation()
    run, events = run_to_end()
    assert fakes.calls_of("chair") == []
    assert events[-1]["type"] == "complete"
    assert saves[0]["stage3"]["content"] is None and saves[0]["stage3"]["error"]
    assert saves[0]["stage2_skipped"] is True


def test_internal_error_saves_error_message(env, monkeypatch):
    install, saves = env
    install()
    new_conversation()

    def broken(*args, **kwargs):
        raise KeyError("boom")

    monkeypatch.setattr(council, "calculate_aggregate_rankings", broken)
    run, events = run_to_end()
    message = saves[0]
    assert events[-1] == {"type": "error", "message": "Internal error: KeyError", "usage": message["usage"]}
    assert message["status"] == "error"
    assert message["error"] == "Internal error: KeyError"
    assert message["stage3"] == {"member_id": "chairman", "content": None, "error": "Internal error: KeyError"}
    assert len(saves) == 1


KEY_ORDER = [
    "role", "status", "error", "council", "stage1", "stage2", "stage2_skipped",
    "stage3", "label_to_member", "aggregate_rankings", "usage", "created_at",
]


def test_build_message_failure_saves_fallback_error(env, monkeypatch):
    install, saves = env
    install()
    new_conversation()

    def broken(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(CouncilRun, "_build_message", broken)
    run, events = run_to_end()
    assert len(saves) == 1
    message = saves[0]
    assert events[-1] == {"type": "error", "message": "Internal error: RuntimeError", "usage": message["usage"]}
    assert list(message) == KEY_ORDER
    assert message["status"] == "error"
    assert message["error"] == "Internal error: RuntimeError"
    assert message["council"] == {"members": MEMBERS, "chairman": CHAIRMAN}
    assert message["stage3"] == {"member_id": "chairman", "content": None, "error": "Internal error: RuntimeError"}
    # What is known about the calls is kept
    assert len(message["usage"]) == 3 + 3 + 1
    assert saved_messages()[-1] == message
    assert run.phase == "closed" and "c1" not in ACTIVE_RUNS
    # The task ends normally: no unretrieved exception
    assert run._task.done() and run._task.exception() is None


def test_build_message_failure_after_stop_still_saves_once(env, monkeypatch):
    install, saves = env
    install(hang={("answer", "p/a")})
    new_conversation()

    def broken(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(CouncilRun, "_build_message", broken)
    run, seen, rest = run_until(lambda seen: has(seen, "member_delta", 1, "m1"))
    assert len(saves) == 1
    assert saves[0]["status"] == "error"
    assert rest[-1] is None
    assert run._task.exception() is None


def test_finalize_failure_still_ends_stream_and_task(env, monkeypatch):
    install, saves = env
    install()
    new_conversation()

    async def broken(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(CouncilRun, "_finalize", broken)
    run, events = run_to_end()
    assert saves == []
    assert run.phase == "closed" and "c1" not in ACTIVE_RUNS
    assert run._task.done() and run._task.exception() is None


# --- shuffle ---

def test_stage2_labels_follow_seeded_shuffle():
    stage1 = [{"member_id": m["id"], "content": f"text {m['id']}", "error": None} for m in MEMBERS]

    for seed in range(5):
        rankers, l2m, messages = council.build_stage2_plan("Q?", stage1, MEMBERS, random.Random(seed))
        expected = list(stage1)
        random.Random(seed).shuffle(expected)
        assert l2m == {chr(65 + i): e["member_id"] for i, e in enumerate(expected)}
        # The prompt lists answers in label order
        prompt = messages[0]["content"]
        assert prompt.index(f"Response A:\ntext {l2m['A']}") < prompt.index(f"Response B:\ntext {l2m['B']}")
        # Rankers stay in council order
        assert [m["id"] for m in rankers] == ["m1", "m2", "m3"]

    mappings = {
        tuple(council.build_stage2_plan("Q?", stage1, MEMBERS, random.Random(s))[1].values())
        for s in range(20)
    }
    assert len(mappings) > 1


# --- history ---

def _assistant(content, status=None, response_key="content"):
    message = {"role": "assistant", "stage3": {"member_id": "chairman", response_key: content}}
    if status is not None:
        message["status"] = status
    return message


def test_build_history_keeps_complete_and_old_format_only():
    messages = [
        {"role": "user", "content": "q1"}, _assistant("a1", "complete"),
        {"role": "user", "content": "q2"}, _assistant("partial", "cancelled"),
        {"role": "user", "content": "q3"}, _assistant(None, "error"),
        {"role": "user", "content": "q4"}, _assistant("a4"),  # no status: old format
        {"role": "user", "content": "q5"}, _assistant("a5", response_key="response"),  # pre-stage-1
        {"role": "user", "content": "q6"}, _assistant(None, "complete"),  # chairman failed
        {"role": "user", "content": "q7"},  # never answered
        {"role": "user", "content": "q8"}, _assistant("a8", "complete"),
    ]
    assert council.build_history(messages) == [
        {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q4"}, {"role": "assistant", "content": "a4"},
        {"role": "user", "content": "q5"}, {"role": "assistant", "content": "a5"},
        {"role": "user", "content": "q8"}, {"role": "assistant", "content": "a8"},
    ]
    assert council.build_history([]) == []


def test_history_goes_to_stage1_and_chairman_only(env):
    install, saves = env
    fakes = install()
    new_conversation()
    history = [{"role": "user", "content": "old q"}, {"role": "assistant", "content": "old a"}]
    run_to_end(history=history, generate_title=True)

    for kind in ("answer", "chair"):
        for _model, messages in fakes.calls_of(kind):
            assert messages[:2] == history
            assert len(messages) == 3
    assert fakes.calls_of("answer")[0][1][2] == {"role": "user", "content": "Q?"}
    for kind in ("rank", "title"):
        for _model, messages in fakes.calls_of(kind):
            assert len(messages) == 1 and "old q" not in messages[0]["content"]


# --- answer length (stage 1 system instruction) ---

@pytest.mark.parametrize("answer_length, expected", [
    ("off", None),
    ("normal", council.STAGE1_NORMAL_INSTRUCTION),
    ("tight", council.STAGE1_TIGHT_INSTRUCTION),
])
def test_stage1_system_instruction_by_answer_length(env, answer_length, expected):
    install, saves = env
    fakes = install()
    new_conversation()
    run_to_end(answer_length=answer_length, generate_title=True)

    assert fakes.systems_of("answer") == [expected] * len(MEMBERS)
    # Rankings, the chairman and the title never get it
    for kind in ("rank", "chair", "title"):
        assert fakes.systems_of(kind) and set(fakes.systems_of(kind)) == {None}
    # Not stored in the council snapshot
    assert saved_messages()[1]["council"] == {"members": MEMBERS, "chairman": CHAIRMAN}


def test_stage1_instruction_texts():
    normal = council.STAGE1_NORMAL_INSTRUCTION
    assert "Answer in the language of the question." in normal
    assert "Use full sentences." in normal
    tight = council.STAGE1_TIGHT_INSTRUCTION
    assert tight.startswith(normal) and "under about 200 words" in tight
    assert council.stage1_system_prompt("off") is None
    # Unknown or missing values use the default (normal)
    assert council.stage1_system_prompt(None) == normal
    assert council.stage1_system_prompt("huge") == normal


def test_answer_length_snapshot_per_run(env):
    install, saves = env
    fakes = install()
    new_conversation()
    settings.update_settings({"answer_length": "tight"})

    async def go():
        run = make_run()
        # Changed after the run was created: this run keeps "tight"
        settings.update_settings({"answer_length": "off"})
        run.start()
        await drain(run)
        await run.wait_closed()
        return run

    run = asyncio.run(go())
    assert run.answer_length == "tight"
    assert fakes.systems_of("answer") == [council.STAGE1_TIGHT_INSTRUCTION] * len(MEMBERS)


# --- crash repair ---

def test_with_missing_answers_repairs_on_read():
    q1 = {"role": "user", "content": "q1"}
    a1 = {"role": "assistant", "status": "complete"}
    q2 = {"role": "user", "content": "q2"}
    q3 = {"role": "user", "content": "q3"}
    placeholder = storage.crash_placeholder()

    assert placeholder == {
        "role": "assistant",
        "status": "error",
        "error": "No answer was saved (the backend stopped before finishing)",
        "council": None,
        "stage1": [],
        "stage2": [],
        "stage2_skipped": False,
        "stage3": None,
        "label_to_member": {},
        "aggregate_rankings": [],
        "usage": [],
        "created_at": None,
    }
    messages = [q1, a1, q2, q3]
    assert storage.with_missing_answers(messages, run_active=False) == [q1, a1, q2, placeholder, q3, placeholder]
    # The last question is still being answered
    assert storage.with_missing_answers(messages, run_active=True) == [q1, a1, q2, placeholder, q3]
    assert storage.with_missing_answers([q1, a1], run_active=False) == [q1, a1]
    # Input is not modified
    assert messages == [q1, a1, q2, q3]


# --- HTTP: endpoint, title rule, crash repair ---

@pytest.fixture
def client(env, default_council):
    from fastapi.testclient import TestClient
    from backend import main

    default_council(MEMBERS, CHAIRMAN)
    return TestClient(main.app)


def _post(client, conversation_id, content="Q?"):
    response = client.post(f"/api/conversations/{conversation_id}/message/stream", json={"content": content})
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_title_generated_while_title_is_default(env, client):
    install, saves = env
    fakes = install()
    conv = client.post("/api/conversations", json={}).json()

    # Title call fails: the title stays default ...
    fakes.fail.add(("title", council.TITLE_MODEL["model"]))
    events = _post(client, conv["id"], "first")
    assert storage.get_conversation(conv["id"])["title"] == "New Conversation"
    assert events[-1]["type"] == "complete"

    # ... so the next message tries again
    fakes.fail.clear()
    events = _post(client, conv["id"], "second")
    assert [e for e in events if e["type"] == "title_complete"] == [{
        "type": "title_complete",
        "data": {"title": "Test Title"},
        "usage": record("title", "title", council.TITLE_MODEL["model"]),
    }]
    assert storage.get_conversation(conv["id"])["title"] == "Test Title"

    # Once set, no more title calls
    before = len(fakes.calls_of("title"))
    events = _post(client, conv["id"], "third")
    assert "title_complete" not in [e["type"] for e in events]
    assert len(fakes.calls_of("title")) == before


def test_second_message_gets_history_of_first(env, client):
    install, saves = env
    fakes = install()
    conv = client.post("/api/conversations", json={}).json()
    _post(client, conv["id"], "first")
    _post(client, conv["id"], "second")
    last_answer_call = fakes.calls_of("answer")[-1][1]
    assert last_answer_call == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "final by p/chair"},
        {"role": "user", "content": "second"},
    ]


def test_stream_endpoint_uses_answer_length_setting(env, client):
    install, saves = env
    fakes = install()
    conv = client.post("/api/conversations", json={}).json()
    assert client.put("/api/settings", json={"answer_length": "off"}).status_code == 200
    _post(client, conv["id"], "first")
    assert set(fakes.systems_of("answer")) == {None}

    fakes.systems.clear()
    client.put("/api/settings", json={"answer_length": "tight"})
    _post(client, conv["id"], "second")
    assert set(fakes.systems_of("answer")) == {council.STAGE1_TIGHT_INSTRUCTION}


def test_get_conversation_repairs_unanswered_question(env, client):
    conv = client.post("/api/conversations", json={}).json()
    storage.add_user_message(conv["id"], "lost")
    messages = client.get(f"/api/conversations/{conv['id']}").json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["status"] == "error"
    assert messages[1]["error"] == storage.CRASH_ERROR
    # The file itself is unchanged
    assert len(saved_messages(conv["id"])) == 1

    # Not repaired while a run is active for the conversation
    ACTIVE_RUNS[conv["id"]] = object()
    messages = client.get(f"/api/conversations/{conv['id']}").json()["messages"]
    assert [m["role"] for m in messages] == ["user"]


# --- ASGI level: client disconnect cancels the run ---

def _scope(path, body):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"127.0.0.1:8001"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8001),
    }


def _asgi_disconnect(block_send_on_delta):
    """POST the question, disconnect after the first member_delta frame."""
    from backend import main

    body = json.dumps({"content": "Q?"}).encode()
    path = "/api/conversations/c1/message/stream"

    async def go():
        got_delta = asyncio.Event()
        disconnect = asyncio.Event()
        sent = []
        body_sent = False

        async def receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and b"member_delta" in message.get("body", b""):
                got_delta.set()
                if block_send_on_delta:
                    # Slow client: the body generator stays suspended at yield
                    await asyncio.Event().wait()

        app_task = asyncio.create_task(main.app(_scope(path, body), receive, send))
        await asyncio.wait_for(got_delta.wait(), 5)
        disconnect.set()
        await asyncio.wait_for(app_task, 5)
        return sent

    return asyncio.run(go())


@pytest.mark.parametrize("block_send_on_delta", [False, True])
def test_client_disconnect_cancels_and_saves_once(env, default_council, block_send_on_delta):
    install, saves = env
    default_council(MEMBERS, CHAIRMAN)
    hang = {("answer", m["model"]) for m in MEMBERS} | {("title", council.TITLE_MODEL["model"])}
    fakes = install(hang=hang)
    storage.create_conversation("c1")

    sent = _asgi_disconnect(block_send_on_delta)

    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 200
    assert len(saves) == 1
    messages = saved_messages()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    message = messages[1]
    assert message["status"] == "cancelled"
    assert all(e["error"] == "Cancelled" for e in message["stage1"])
    assert all(e["content"] == "answer " for e in message["stage1"])
    # Every provider stream was closed before the response returned
    assert sorted(fakes.opened) == sorted(hang)
    assert sorted(fakes.opened) == sorted(fakes.closed)
    # The unfinished title was cancelled, not saved
    assert storage.get_conversation("c1")["title"] == "New Conversation"
    assert ACTIVE_RUNS == {}


def test_new_question_replaces_active_run(env):
    install, saves = env
    install(hang={("answer", "p/a")})
    new_conversation()

    async def go():
        first = make_run()
        first.start()
        while not has([await first.events.get()], "member_delta", 1, "m1"):
            pass
        # What the endpoint does for a new POST to the same conversation
        previous = ACTIVE_RUNS.get("c1")
        assert previous is first
        previous.stop()
        await asyncio.wait_for(previous.wait_closed(), 5)
        return first

    first = asyncio.run(go())
    assert first.status == "cancelled"
    assert len(saves) == 1
    assert "c1" not in ACTIVE_RUNS


def test_new_question_does_not_wait_forever_for_previous_run(env, client, monkeypatch):
    from backend import main

    install, saves = env
    install()
    conv = client.post("/api/conversations", json={}).json()

    class StuckRun:
        stopped = False

        def stop(self):
            self.stopped = True

        async def wait_closed(self):
            await asyncio.Event().wait()

    stuck = StuckRun()
    ACTIVE_RUNS[conv["id"]] = stuck
    monkeypatch.setattr(main, "CLOSE_TIMEOUT", 0.05)
    events = _post(client, conv["id"], "new")
    assert stuck.stopped
    assert events[-1]["type"] == "complete"
    assert len(saves) == 1


def test_relay_batches_frames_and_ends_on_sentinel():
    async def go():
        run = make_run()
        run._emit({"type": "stage1_start", "metadata": {}})
        run._emit({"type": "stage3_start"})
        run.events.put_nowait(None)
        return [chunk async for chunk in run_module.relay(run)]

    chunks = asyncio.run(go())
    assert chunks == [
        'data: {"type": "stage1_start", "metadata": {}}\n\n'
        'data: {"type": "stage3_start"}\n\n'
    ]


# --- usage records ---

def test_usage_of_cancelled_and_failed_calls(env):
    install, saves = env
    install(fail={("answer", "p/b")}, hang={("answer", "p/a")})
    new_conversation()

    def ready(seen):
        return (
            has(seen, "member_delta", 1, "m1")
            and has(seen, "member_error", 1, "m2")
            and has(seen, "member_complete", 1, "m3")
        )

    run_until(ready)
    # In flight at Stop and failed calls: recorded with unknown usage
    assert saves[0]["usage"] == [unknown("m1", 1), unknown("m2", 1), record("m3", 1)]


def test_usage_when_stopped_in_stage3(env):
    install, saves = env
    install(hang={("chair", "p/chair")})
    new_conversation()
    run_until(lambda seen: has(seen, "member_delta", 3, "chairman"))
    usage = saves[0]["usage"]
    assert len(usage) == 3 + 3 + 1
    assert usage[-1] == unknown("chairman", 3)
    assert all(r["cost_source"] == "provider" for r in usage[:-1])


def test_usage_empty_when_no_call_was_made(env):
    install, saves = env
    install()
    new_conversation()

    async def go():
        run = make_run()
        run.start()
        run.stop()
        await asyncio.wait_for(run.wait_closed(), 5)

    asyncio.run(go())
    assert saves[0]["usage"] == []


def test_cancelled_title_call_is_recorded(env):
    install, saves = env
    title_model = council.TITLE_MODEL["model"]
    install(hang={("title", title_model), ("rank", "p/a")})
    new_conversation()
    run_until(lambda seen: has(seen, "member_delta", 2, "m1"), generate_title=True)
    usage = saves[0]["usage"]
    assert usage[-1] == unknown("title", "title", title_model)
    assert unknown("m1", 2) in usage


def test_failed_title_call_is_recorded_and_sent(env):
    install, saves = env
    title_model = council.TITLE_MODEL["model"]
    install(fail={("title", title_model)})
    new_conversation()
    run, events = run_to_end(generate_title=True)
    title_event = next(e for e in events if e["type"] == "title_complete")
    assert title_event["data"] == {"title": "New Conversation"}
    assert title_event["usage"] == unknown("title", "title", title_model)
    assert saves[0]["usage"][-1] == unknown("title", "title", title_model)


def test_no_title_record_without_title_call(env):
    install, saves = env
    install()
    new_conversation()
    run_to_end()
    assert "title" not in [r["member_id"] for r in saves[0]["usage"]]


def _catalog_transport(calls):
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"data": [
            {"id": m["model"], "pricing": {"prompt": "0.000001", "completion": "0.000002"}}
            for m in MEMBERS
        ] + [{"id": "p/chair", "pricing": {"prompt": "0.00001", "completion": "0.00003"}}]})
    return httpx.MockTransport(handler)


def test_finalizer_estimates_costs_from_catalog(env, monkeypatch):
    install, saves = env
    install(cost=None)
    calls = []
    monkeypatch.setattr(pricing, "_transport", _catalog_transport(calls))
    new_conversation()
    run, events = run_to_end()

    # The catalog is prefetched when the run starts (one fetch for all calls)
    completes = [e for e in events if e["type"] == "member_complete"]
    assert all(e["usage"]["input_tokens"] == 3 for e in completes)

    # The saved message is priced from the catalog
    assert len(calls) == 1
    usage = saves[0]["usage"]
    assert all(r["cost_source"] == "estimated" for r in usage)
    assert usage[0]["cost_usd"] == pytest.approx(3 * 0.000001 + 5 * 0.000002)
    assert usage[-1]["member_id"] == "chairman"
    assert usage[-1]["cost_usd"] == pytest.approx(3 * 0.00001 + 5 * 0.00003)
    assert events[-1] == {"type": "complete", "status": "complete", "usage": usage}


def test_finalizer_keeps_unknown_when_catalog_fails(env):
    install, saves = env
    install(cost=None)
    new_conversation()
    run, events = run_to_end()
    # conftest's transport refuses every request
    usage = saves[0]["usage"]
    assert all(r["cost_source"] == "unknown" and r["cost_usd"] is None for r in usage)
    assert all(r["input_tokens"] == 3 and r["output_tokens"] == 5 for r in usage)
    assert events[-1]["type"] == "complete"


def test_title_update_failure_still_saves_answer(env, monkeypatch):
    install, saves = env
    install()
    new_conversation()

    def broken(conversation_id, title):
        raise OSError("disk full")

    monkeypatch.setattr(storage, "update_conversation_title", broken)
    run, events = run_to_end(generate_title=True)
    assert run.status == "complete"
    assert events[-1] == {"type": "complete", "status": "complete", "usage": saves[0]["usage"]}
    assert len(saves) == 1
    assert saved_messages()[1]["status"] == "complete"
    assert storage.get_conversation("c1")["title"] == "New Conversation"


# --- catalog prefetch ---

def _slow_catalog_transport(calls, started, release):
    """Catalog that answers only after `release` is set."""
    async def handler(request):
        calls.append(str(request.url))
        started.set()
        await release.wait()
        return httpx.Response(200, json={"data": [
            {"id": m["model"], "pricing": {"prompt": "0.000001", "completion": "0.000002"}}
            for m in MEMBERS
        ]})
    return httpx.MockTransport(handler)


def test_catalog_prefetch_starts_with_run_and_stop_does_not_wait(env, monkeypatch):
    install, saves = env
    install(cost=None, hang={("answer", "p/a")})
    new_conversation()
    calls = []
    monkeypatch.setattr(run_module, "CATALOG_WAIT", 30.0)

    async def go():
        started, release = asyncio.Event(), asyncio.Event()
        monkeypatch.setattr(pricing, "_transport", _slow_catalog_transport(calls, started, release))
        run = make_run()
        run.start()
        # The fetch starts while stage 1 is still running (m1 hangs)
        await asyncio.wait_for(started.wait(), 5)
        seen = []
        while not (has(seen, "member_complete", 1, "m2") and has(seen, "member_complete", 1, "m3")):
            seen.append(await asyncio.wait_for(run.events.get(), 5))
        run.stop()
        # Cancelled: saved without waiting for the catalog
        await asyncio.wait_for(run.wait_closed(), 1)
        task = run._catalog_task
        assert task is not None and not task.done()
        release.set()
        await asyncio.wait_for(task, 5)
        return run, task

    run, task = asyncio.run(go())
    assert run.status == "cancelled"
    assert len(saves) == 1 and saves[0]["status"] == "cancelled"
    # m2 and m3 have tokens but stay unknown (cannot be re-priced later)
    finished = [r for r in saves[0]["usage"] if r["input_tokens"] is not None]
    assert [r["member_id"] for r in finished] == ["m2", "m3"]
    assert all(r["cost_source"] == "unknown" for r in finished)
    # The shared fetch was not cancelled and loaded the catalog
    assert not task.cancelled() and task.exception() is None
    assert len(calls) == 1
    assert pricing.catalog_price("p/a") is not None


def test_finalize_waits_for_catalog_at_most_catalog_wait(env, monkeypatch):
    install, saves = env
    install(cost=None)
    new_conversation()
    calls = []
    monkeypatch.setattr(run_module, "CATALOG_WAIT", 0.05)

    async def go():
        started, release = asyncio.Event(), asyncio.Event()
        monkeypatch.setattr(pricing, "_transport", _slow_catalog_transport(calls, started, release))
        run = make_run()
        run.start()
        events = await asyncio.wait_for(drain(run), 5)
        await asyncio.wait_for(run.wait_closed(), 5)
        task = run._catalog_task
        # The timeout did not cancel the shared fetch
        assert not task.done()
        release.set()
        await asyncio.wait_for(task, 5)
        return run, events, task

    run, events, task = asyncio.run(go())
    assert run.status == "complete"
    assert len(saves) == 1
    assert all(r["cost_source"] == "unknown" for r in saves[0]["usage"])
    assert events[-1] == {"type": "complete", "status": "complete", "usage": saves[0]["usage"]}
    assert not task.cancelled() and task.exception() is None
    assert len(calls) == 1


def _write_direct_models(entries):
    import os
    os.makedirs(os.path.dirname(direct_models.MODELS_PATH), exist_ok=True)
    with open(direct_models.MODELS_PATH, "w") as f:
        json.dump({"prices_updated": None, "models": entries}, f)


def _priced(model_id, price=1.0):
    return {"provider": "p", "id": model_id, "openrouter_id": f"p/{model_id}", "name": model_id,
            "input_usd_per_mtok": price, "output_usd_per_mtok": price}


def test_direct_mode_prefetches_only_without_models_json_price(env, monkeypatch):
    settings.update_settings({"key_mode": "direct"})
    _write_direct_models([_priced("a"), _priced("b"), _priced("c"), _priced("chair")])
    assert make_run()._needs_catalog() is False
    # The title model (not listed) needs the catalog
    assert make_run(generate_title=True)._needs_catalog() is True
    _write_direct_models([_priced("a"), _priced("b"), _priced("c"), _priced("chair", None)])
    assert make_run()._needs_catalog() is True
    # OpenRouter mode: the catalog is the only fallback, always prefetched
    settings.update_settings({"key_mode": "openrouter"})
    _write_direct_models([_priced("a"), _priced("b"), _priced("c"), _priced("chair")])
    assert make_run()._needs_catalog() is True


def test_direct_mode_fully_priced_run_never_fetches_catalog(env, monkeypatch):
    install, saves = env
    fakes = install(cost=None)
    # Like the real registry: the direct model id is sent
    monkeypatch.setattr(
        council, "get_provider",
        lambda member, key_mode=None: (FakeProvider(fakes), call_target(member)[1], None),
    )
    settings.update_settings({"key_mode": "direct"})
    _write_direct_models([_priced("a"), _priced("b"), _priced("c"), _priced("chair")])
    calls = []
    monkeypatch.setattr(pricing, "_transport", _catalog_transport(calls))
    new_conversation()
    run, events = run_to_end()
    assert run._catalog_task is None
    assert calls == []
    usage = saves[0]["usage"]
    assert all(r["cost_source"] == "estimated" for r in usage)
    assert usage[0]["cost_usd"] == pytest.approx(8 / 1_000_000)


# --- a late save lands right after its own question ---

def _late_save_race(env, default_council, monkeypatch, a_saves_first):
    """
    Question A's run finishes, but its save hangs past CLOSE_TIMEOUT while
    question B is posted (B stops A, gives up waiting and saves its question).
    """
    import threading

    from backend import main
    from backend.main import SendMessageRequest

    install, saves = env
    install()
    default_council(MEMBERS, CHAIRMAN)
    storage.create_conversation("c1")
    monkeypatch.setattr(main, "CLOSE_TIMEOUT", 0.1)

    entered, release = threading.Event(), threading.Event()
    results = []
    inner_add = storage.add_assistant_message

    def slow_first_add(conversation_id, message, *args):
        if not entered.is_set():
            # Run A's save (worker thread) hangs until released
            entered.set()
            release.wait(5)
        inner_add(conversation_id, message, *args)
        results.append(saved_messages())

    monkeypatch.setattr(storage, "add_assistant_message", slow_first_add)

    async def go():
        a = (await main.send_message_stream("c1", SendMessageRequest(content="A"))).run
        a.start()
        await asyncio.to_thread(entered.wait, 5)
        # B arrives while A is finalizing: stop() is a no-op and the wait times out
        b = (await main.send_message_stream("c1", SendMessageRequest(content="B"))).run
        assert a.phase == "finalizing"
        mid = saved_messages()
        if a_saves_first:
            release.set()
            await asyncio.wait_for(a.wait_closed(), 5)
        b.start()
        await asyncio.wait_for(b.wait_closed(), 5)
        if not a_saves_first:
            release.set()
            await asyncio.wait_for(a.wait_closed(), 5)
        c = (await main.send_message_stream("c1", SendMessageRequest(content="C"))).run
        return a, b, c, mid

    return asyncio.run(go())


@pytest.mark.parametrize("a_saves_first", [True, False])
def test_late_save_lands_after_its_own_question(env, default_council, monkeypatch, a_saves_first):
    a, b, c, mid = _late_save_race(env, default_council, monkeypatch, a_saves_first)
    assert a.status == "complete" and b.status == "complete"

    # While A was still saving, B's question was already stored after A's
    assert [(m["role"], m.get("content")) for m in mid] == [("user", "A"), ("user", "B")]

    messages = saved_messages()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert [messages[0]["content"], messages[2]["content"], messages[4]["content"]] == ["A", "B", "C"]
    assert messages[1] is not None and messages[1] == a.saved_message
    assert messages[3] == b.saved_message
    # Every user message has its own id; each run knows the id of its question
    assert [m["id"] for m in messages if m["role"] == "user"] == [a.question_id, b.question_id, c.question_id]
    assert len({a.question_id, b.question_id, c.question_id}) == 3

    # The third question gets both earlier exchanges, in order
    final = "final by p/chair"
    assert c.history == [
        {"role": "user", "content": "A"}, {"role": "assistant", "content": final},
        {"role": "user", "content": "B"}, {"role": "assistant", "content": final},
    ]
    # Only C (still unanswered, its run never started) gets a crash placeholder
    repaired = storage.with_missing_answers(messages, run_active=False)
    assert [m["role"] for m in repaired] == ["user", "assistant"] * 3
    assert repaired[5]["error"] == storage.CRASH_ERROR
    assert storage.with_missing_answers(messages, run_active=True) == messages


def test_add_assistant_message_goes_after_its_question(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    storage.create_conversation("c1")
    storage.add_user_message("c1", "A", "qa")
    storage.add_user_message("c1", "B", "qb")
    storage.add_user_message("c1", "C")  # generated id

    assert storage.add_assistant_message("c1", {"role": "assistant", "n": "b"}, "qb") is True
    assert storage.add_assistant_message("c1", {"role": "assistant", "n": "a"}, "qa") is True
    messages = saved_messages()
    assert [m.get("id", m.get("n")) for m in messages[:4]] == ["qa", "a", "qb", "b"]
    assert messages[4]["content"] == "C" and isinstance(messages[4]["id"], str) and messages[4]["id"]

    # Single writer: an answered question never gets a second answer
    assert storage.add_assistant_message("c1", {"role": "assistant", "n": "dup"}, "qa") is False
    assert len(saved_messages()) == 5

    # Unknown id (or none): appended, as before
    assert storage.add_assistant_message("c1", {"role": "assistant", "n": "x"}, "nope") is True
    assert saved_messages()[-1]["n"] == "x"

    # Deleted conversation: still a no-op
    storage.delete_conversation("c1")
    assert storage.add_assistant_message("c1", {"role": "assistant"}, "qa") is False
    assert not os.path.exists(storage.get_conversation_path("c1"))


def test_old_format_conversation_without_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    old = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "stage1": [], "stage2": [], "stage3": {"model": "x", "response": "a1"}},
        {"role": "user", "content": "q2"},
    ]
    storage.save_conversation({"id": "old", "created_at": "2025-01-01T00:00:00", "title": "T", "messages": old})

    # A save without a question id is appended, like before
    assert storage.add_assistant_message("old", {"role": "assistant", "status": "complete",
                                                 "stage3": {"content": "a2"}}) is True
    storage.add_user_message("old", "q3", "q3id")
    messages = saved_messages("old")
    assert messages[:3] == old
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert council.build_history(messages) == [
        {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"},
    ]
    assert storage.add_assistant_message("old", {"role": "assistant", "n": 3}, "q3id") is True
    assert saved_messages("old")[-1] == {"role": "assistant", "n": 3}
