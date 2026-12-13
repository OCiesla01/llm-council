"""Council in the request body, key mode snapshot per run, DELETE (fake providers, no network)."""

import asyncio
import json
import os

import pytest
from fastapi.testclient import TestClient

from backend import council, settings, storage
from backend.config import build_members
from backend.providers import Delta, Usage
from backend.run import ACTIVE_RUNS, CouncilRun

MEMBERS = build_members(["p/a", "p/b"])
CHAIRMAN = {"provider": "p", "model": "p/chair", "label": "chair"}


class Fakes:
    """Fake registry: records (model, key_mode) of every call; answers can be held."""

    def __init__(self):
        self.calls = []
        self.hold = None  # asyncio.Event: stage-1 answers wait for it
        self.answering = None  # asyncio.Event: set when a stage-1 answer started

    def get_provider(self, member, key_mode=None):
        self.calls.append((member["model"], key_mode))
        return FakeProvider(self), member["model"], None


class FakeProvider:
    def __init__(self, fakes):
        self.fakes = fakes

    async def stream(self, model, messages, system=None, *, timeout):
        last = messages[-1]["content"]
        if "evaluating different responses" in last:
            text = "FINAL RANKING:\n1. Response A\n2. Response B"
        elif "Generate a very short title" in last:
            text = "Title"
        elif "Chairman of an LLM Council" in last:
            text = "final"
        else:
            text = f"answer from {model}"
            yield Delta("answer ")
            if self.fakes.answering is not None:
                self.fakes.answering.set()
            if self.fakes.hold is not None:
                await self.fakes.hold.wait()
            text = text[len("answer "):]
        await asyncio.sleep(0)
        yield Delta(text)
        yield Usage(1, 2, cost=0.001)


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path / "conv"))
    f = Fakes()
    monkeypatch.setattr(council, "get_provider", f.get_provider)
    ACTIVE_RUNS.clear()
    yield f
    ACTIVE_RUNS.clear()


@pytest.fixture
def client(fakes, default_council):
    from backend import main

    default_council(MEMBERS, CHAIRMAN)
    return TestClient(main.app)


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def _new(client):
    return client.post("/api/conversations", json={}).json()["id"]


# --- council in the request body ---

def test_request_council_gets_ids_and_labels(client, fakes):
    settings.update_settings({"personas": [{"id": "s1", "name": "Sceptic", "system_prompt": "Doubt."}]})
    conv = _new(client)
    body = {
        "content": "Q?",
        "council": {
            "members": [
                {"provider": "p", "model": "p/a"},
                {"provider": "p", "model": "p/a", "persona_id": "s1"},
                {"provider": "q", "model": "q/b", "persona_id": None},
            ],
            "chairman": {"provider": "q", "model": "q/chair"},
        },
    }
    events = _events(client.post(f"/api/conversations/{conv}/message/stream", json=body))
    assert events[-1]["type"] == "complete"

    expected = {
        "members": [
            {"id": "m1", "provider": "p", "model": "p/a", "label": "a", "persona_id": None, "persona": None},
            # Same model, different persona: no suffix needed
            {"id": "m2", "provider": "p", "model": "p/a", "label": "a - Sceptic", "persona_id": "s1",
             "persona": {"name": "Sceptic", "system_prompt": "Doubt."}},
            {"id": "m3", "provider": "q", "model": "q/b", "label": "b", "persona_id": None, "persona": None},
        ],
        "chairman": {"provider": "q", "model": "q/chair", "label": "chair"},
    }
    assert events[0] == {"type": "stage1_start", "metadata": {"council": expected}}
    message = storage.get_conversation(conv)["messages"][1]
    assert message["council"] == expected
    assert [e["member_id"] for e in message["stage1"]] == ["m1", "m2", "m3"]
    assert message["stage3"]["content"] == "final"
    # Same model twice = two independent calls; the chairman is the requested one
    models = [model for model, _ in fakes.calls]
    # Stage 1 + stage 2 per member
    assert models.count("p/a") == 4 and models.count("q/b") == 2
    assert ("q/chair", "openrouter") in fakes.calls


def test_default_preset_used_when_council_absent(client, fakes):
    conv = _new(client)
    events = _events(client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?"}))
    assert events[-1]["type"] == "complete"
    snapshot = storage.get_conversation(conv)["messages"][1]["council"]
    assert snapshot == {"members": [{**m, "persona_id": None, "persona": None} for m in MEMBERS], "chairman": CHAIRMAN}

    # A changed default preset is used by the next message
    settings.update_settings({"presets": [
        {"id": "p1", "name": "A", "members": [{"provider": "x", "model": "x/1"}, {"provider": "x", "model": "x/2"}],
         "chairman": {"provider": "x", "model": "x/1"}},
        {"id": "p2", "name": "B", "members": [{"provider": "y", "model": "y/1"}, {"provider": "y", "model": "y/1"}],
         "chairman": {"provider": "y", "model": "y/c"}},
    ], "default_preset_id": "p2"})
    _events(client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q2?"}))
    snapshot = storage.get_conversation(conv)["messages"][3]["council"]
    assert [m["label"] for m in snapshot["members"]] == ["1", "1 #2"]
    assert snapshot["chairman"] == {"provider": "y", "model": "y/c", "label": "c"}


@pytest.mark.parametrize("bad, detail", [
    ("not an object", "council must be an object"),
    ({"members": [{"provider": "p", "model": "p/a"}], "chairman": {"provider": "p", "model": "p/c"}},
     "at least 2 members are required"),
    ({"members": [{"provider": "p", "model": "p/a"}] * 2}, "chairman is required"),
    ({"members": [{"provider": "p", "model": "p/a"}, {"provider": "p", "model": 5}],
      "chairman": {"provider": "p", "model": "p/c"}}, "member model must be a non-empty string"),
    ({"members": [{"provider": "p", "model": "p/a"}] * 2, "chairman": {"provider": "", "model": "p/c"}},
     "chairman provider must be a non-empty string"),
    ({"members": [{"provider": "p", "model": "p/a", "persona_id": 3}] * 2,
      "chairman": {"provider": "p", "model": "p/c"}}, "member persona_id must be a string or null"),
    ({"members": "p/a"}, "members must be a list"),
])
def test_invalid_council_is_rejected_before_saving(client, fakes, bad, detail):
    conv = _new(client)
    response = client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?", "council": bad})
    assert response.status_code == 400
    assert response.json() == {"detail": detail}
    assert storage.get_conversation(conv)["messages"] == []
    assert fakes.calls == []


def test_invalid_council_does_not_stop_active_run(fakes, default_council):
    from backend import main
    from backend.main import SendMessageRequest
    from fastapi import HTTPException

    storage.create_conversation("c1")

    async def go():
        fakes.hold, fakes.answering = asyncio.Event(), asyncio.Event()
        run = CouncilRun("c1", "Q?", MEMBERS, CHAIRMAN)
        run.start()
        await asyncio.wait_for(fakes.answering.wait(), 5)
        with pytest.raises(HTTPException) as info:
            await main.send_message_stream("c1", SendMessageRequest(content="x", council={"members": []}))
        assert info.value.status_code == 400
        assert run.phase == "running"
        fakes.hold.set()
        await asyncio.wait_for(run.wait_closed(), 5)
        return run

    run = asyncio.run(go())
    assert run.status == "complete"


# --- key mode snapshot per run ---

def test_key_mode_switch_mid_run_does_not_affect_the_run(fakes):
    storage.create_conversation("c1")
    storage.add_user_message("c1", "Q?")

    async def go():
        fakes.hold, fakes.answering = asyncio.Event(), asyncio.Event()
        run = CouncilRun("c1", "Q?", MEMBERS, CHAIRMAN, generate_title=True)
        assert run.key_mode == "openrouter"
        run.start()
        await asyncio.wait_for(fakes.answering.wait(), 5)
        # The user switches the mode while stage 1 is running
        settings.update_settings({"key_mode": "direct"})
        fakes.hold.set()
        await asyncio.wait_for(run.wait_closed(), 5)
        later = CouncilRun("c1", "Q?", MEMBERS, CHAIRMAN)
        return run, later

    run, later = asyncio.run(go())
    assert run.status == "complete"
    # Stage 1, stage 2, chairman and title all used the snapshot
    assert len(fakes.calls) == 2 + 2 + 1 + 1
    assert {mode for _, mode in fakes.calls} == {"openrouter"}
    usage = run.saved_message["usage"]
    assert len(usage) == 6 and {r["provider"] for r in usage} == {"openrouter"}
    # A new run takes the new mode
    assert later.key_mode == "direct"


def test_endpoint_snapshots_key_mode(client, fakes):
    settings.update_settings({"key_mode": "direct"})
    conv = _new(client)
    _events(client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?"}))
    assert fakes.calls and {mode for _, mode in fakes.calls} == {"direct"}


# --- DELETE /api/conversations/{id} ---

def test_delete_conversation(client):
    conv = _new(client)
    assert client.delete(f"/api/conversations/{conv}").json() == {"ok": True}
    assert storage.get_conversation(conv) is None
    assert client.get("/api/conversations").json() == []
    assert client.delete(f"/api/conversations/{conv}").status_code == 404


def test_delete_missing_or_unsafe_id(client):
    assert client.delete("/api/conversations/nope").status_code == 404
    assert client.delete("/api/conversations/..%5Csettings").status_code == 404
    assert storage.delete_conversation("../x") is False
    assert storage.delete_conversation("..\\x") is False


def test_delete_stops_active_run_first(fakes, monkeypatch):
    from backend import main

    storage.create_conversation("c1")
    storage.add_user_message("c1", "Q?")
    saved = []
    real_add = storage.add_assistant_message

    def add(conversation_id, message, *args):
        saved.append(message)
        real_add(conversation_id, message, *args)

    monkeypatch.setattr(storage, "add_assistant_message", add)

    async def go():
        fakes.hold, fakes.answering = asyncio.Event(), asyncio.Event()
        run = CouncilRun("c1", "Q?", MEMBERS, CHAIRMAN)
        run.start()
        await asyncio.wait_for(fakes.answering.wait(), 5)
        result = await main.delete_conversation("c1")
        return run, result

    run, result = asyncio.run(go())

    assert result == {"ok": True}
    # The run was stopped and saved before the file was deleted
    assert run.phase == "closed" and run.status == "cancelled"
    assert len(saved) == 1 and saved[0]["status"] == "cancelled"
    assert ACTIVE_RUNS == {}
    assert not os.path.exists(storage.get_conversation_path("c1"))


def test_delete_when_run_does_not_close_in_time(fakes, monkeypatch, capsys):
    import threading

    from backend import main

    storage.create_conversation("c1")
    storage.add_user_message("c1", "Q?")
    monkeypatch.setattr(main, "CLOSE_TIMEOUT", 0.2)
    release = threading.Event()
    results = []
    real_add = storage.add_assistant_message

    def slow_add(conversation_id, message, *args):
        # The run's save hangs (worker thread) past CLOSE_TIMEOUT
        release.wait(5)
        results.append(real_add(conversation_id, message, *args))
        return results[-1]

    monkeypatch.setattr(storage, "add_assistant_message", slow_add)

    async def go():
        fakes.hold, fakes.answering = asyncio.Event(), asyncio.Event()
        run = CouncilRun("c1", "Q?", MEMBERS, CHAIRMAN)
        run.start()
        await asyncio.wait_for(fakes.answering.wait(), 5)
        result = await main.delete_conversation("c1")
        # Deleted although the run is still saving
        assert not os.path.exists(storage.get_conversation_path("c1"))
        release.set()
        await asyncio.wait_for(run.wait_closed(), 5)
        return run, result

    run, result = asyncio.run(go())
    assert result == {"ok": True}
    # The late save is a no-op on the missing conversation, not an error
    assert results == [False]
    assert run.status == "cancelled" and run.phase == "closed"
    assert not os.path.exists(storage.get_conversation_path("c1"))
    out = capsys.readouterr().out
    assert "Error saving" not in out and "Error finalizing" not in out
    assert ACTIVE_RUNS == {}


def test_storage_writes_on_missing_conversation_are_no_ops():
    assert storage.add_assistant_message("gone", {"role": "assistant"}) is False
    assert storage.update_conversation_title("gone", "T") is False
    assert storage.add_user_message("gone", "Q?") is False
    assert not os.path.exists(storage.get_conversation_path("gone"))


def test_stream_conversation_deleted_before_question_saved(client, fakes, monkeypatch):
    conv = _new(client)
    real_add = storage.add_user_message

    def add_after_delete(conversation_id, content, *args):
        storage.delete_conversation(conversation_id)
        return real_add(conversation_id, content, *args)

    monkeypatch.setattr(storage, "add_user_message", add_after_delete)
    response = client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation not found"}
    assert fakes.calls == [] and ACTIVE_RUNS == {}
    assert storage.get_conversation(conv) is None


# --- ids never leave the conversations directory ---

UNSAFE_IDS = ["..\\settings", "../settings", "..", "", "a.b", "a b", "c1\\..\\x", None, 5]


@pytest.fixture
def decoy(fakes, tmp_path):
    """A conversation-shaped file next to the conversations directory."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"id": "x", "created_at": "2026-01-01T00:00:00",
                                "title": "decoy", "messages": []}))
    return path


@pytest.mark.parametrize("unsafe", ["..%5Csettings", "..%2Fsettings", "..%5C..%5Csettings"])
def test_unsafe_id_is_not_found(client, fakes, decoy, unsafe):
    before = decoy.read_text()
    assert client.get(f"/api/conversations/{unsafe}").status_code == 404
    response = client.post(f"/api/conversations/{unsafe}/message/stream", json={"content": "Q?"})
    assert response.status_code == 404
    assert client.delete(f"/api/conversations/{unsafe}").status_code == 404
    assert decoy.read_text() == before
    assert fakes.calls == [] and ACTIVE_RUNS == {}


@pytest.mark.parametrize("unsafe", UNSAFE_IDS)
def test_storage_rejects_unsafe_ids(decoy, unsafe):
    before = decoy.read_text()
    assert storage.is_valid_id(unsafe) is False
    assert storage.get_conversation(unsafe) is None
    assert storage.add_user_message(unsafe, "Q?") is False
    assert storage.add_assistant_message(unsafe, {"role": "assistant"}) is False
    assert storage.update_conversation_title(unsafe, "T") is False
    assert storage.delete_conversation(unsafe) is False
    assert storage.save_conversation({"id": unsafe, "messages": []}) is False
    with pytest.raises(ValueError):
        storage.create_conversation(unsafe)
    with pytest.raises(ValueError):
        storage.get_conversation_path(unsafe)
    assert decoy.read_text() == before


def test_generated_ids_are_valid(client):
    conv = _new(client)
    assert storage.is_valid_id(conv)
    assert client.get(f"/api/conversations/{conv}").status_code == 200
