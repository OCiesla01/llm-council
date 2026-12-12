"""Personas (stage 6): settings, seeding, labels, Stage 1 system prompts, Stage 2/3 prompts (mocks only)."""

import asyncio
import json
import os
import random

import pytest
from fastapi.testclient import TestClient

from backend import council, settings, storage
from backend.config import build_council, build_members, make_member_labels
from backend.providers import Delta, Usage
from backend.run import ACTIVE_RUNS

STARTER_IDS = ["skeptic", "engineer", "marketer", "user_advocate"]
SKEPTIC = {"id": "skeptic", "name": "Skeptic", "system_prompt": "Doubt everything."}
ENGINEER = {"id": "engineer", "name": "Engineer", "system_prompt": "Build it simply."}


def _file():
    with open(settings.SETTINGS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _write_file(data):
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _preset(persona_ids=(None, None), preset_id="p1"):
    return {
        "id": preset_id,
        "name": "Mine",
        "members": [{"provider": "a", "model": "a/x", "persona_id": pid} for pid in persona_ids],
        "chairman": {"provider": "c", "model": "c/z"},
    }


@pytest.fixture
def settings_client():
    from backend import main
    return TestClient(main.app)


# --- starters ---

def test_starter_personas_are_valid_and_english():
    starters = settings.starter_personas()
    assert [p["id"] for p in starters] == STARTER_IDS
    assert [p["name"] for p in starters] == ["Skeptic", "Engineer", "Marketer", "User advocate"]
    assert settings.validate_personas(starters) == starters
    for persona in starters:
        prompt = persona["system_prompt"]
        assert prompt.isascii()
        assert "answer the user's question fully and accurately" in prompt
        assert "Do not refuse" in prompt
    # A copy: callers cannot change the module constant
    starters[0]["name"] = "changed"
    assert settings.STARTER_PERSONAS[0]["name"] == "Skeptic"


def test_defaults_endpoint(settings_client):
    response = settings_client.get("/api/personas/defaults")
    assert response.status_code == 200
    assert response.json() == {"personas": settings.STARTER_PERSONAS}


# --- seeding ---

def test_first_run_seeds_starters_once():
    full = settings.ensure_settings()
    assert [p["id"] for p in full["personas"]] == STARTER_IDS
    assert _file()["personas_seeded"] is True


def test_existing_file_with_empty_personas_gets_starters():
    _write_file({"key_mode": "direct", "personas": [], "custom": 1})
    settings.ensure_settings()
    saved = _file()
    assert [p["id"] for p in saved["personas"]] == STARTER_IDS
    assert saved["personas_seeded"] is True
    assert saved["key_mode"] == "direct" and saved["custom"] == 1


def test_seeding_keeps_own_personas_and_adds_only_missing_ids():
    mine = {"id": "skeptic", "name": "My skeptic", "system_prompt": "Mine."}
    other = {"id": "lawyer", "name": "Lawyer", "system_prompt": "Check the law."}
    _write_file({"personas": [other, mine]})
    settings.ensure_settings()
    personas = _file()["personas"]
    assert [p["id"] for p in personas] == ["lawyer", "skeptic", "engineer", "marketer", "user_advocate"]
    assert personas[1] == mine


def test_deleted_starters_do_not_come_back(settings_client):
    settings.ensure_settings()
    assert settings_client.put("/api/settings", json={"personas": [SKEPTIC]}).status_code == 200
    settings.ensure_settings()
    assert _file()["personas"] == [SKEPTIC]
    # Even an empty list stays empty
    settings_client.put("/api/settings", json={"personas": []})
    settings.ensure_settings()
    assert _file()["personas"] == []


def test_personas_seeded_not_writable_via_put(settings_client):
    settings.ensure_settings()
    settings_client.put("/api/settings", json={"personas": [], "personas_seeded": False})
    assert _file()["personas_seeded"] is True
    settings.ensure_settings()
    assert _file()["personas"] == []


def test_invalid_stored_personas_are_not_seeded_or_overwritten():
    _write_file({"personas": "broken"})
    full = settings.ensure_settings()
    saved = _file()
    assert saved["personas"] == "broken" and "personas_seeded" not in saved
    assert full["personas"] == []


def test_seeding_respects_the_persona_limit():
    own = [{"id": f"p{i}", "name": f"P{i}", "system_prompt": "x"} for i in range(29)]
    _write_file({"personas": own})
    settings.ensure_settings()
    personas = _file()["personas"]
    assert len(personas) == settings.MAX_PERSONAS
    assert personas[-1]["id"] == "skeptic"


# --- validation ---

def test_put_personas_normalizes(settings_client):
    settings.ensure_settings()
    body = settings_client.put("/api/settings", json={"personas": [
        {"id": "a_b-1", "name": "  Name  ", "system_prompt": "  prompt \n", "extra": 1},
        {"id": "x" * 40, "name": "n" * 40, "system_prompt": "p" * 4000},
    ]}).json()
    assert body["personas"][0] == {"id": "a_b-1", "name": "Name", "system_prompt": "prompt"}
    assert body["personas"][1]["id"] == "x" * 40
    assert _file()["personas"] == body["personas"]


ID_ERROR = "persona id must be 1-40 characters: a-z, 0-9, _ or -"


@pytest.mark.parametrize("personas, detail", [
    ({}, "personas must be a list"),
    (["skeptic"], "persona must be an object"),
    ([{"name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": "", "name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": "Skeptic", "name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": "a b", "name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": "x" * 41, "name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": 5, "name": "A", "system_prompt": "p"}], ID_ERROR),
    ([{"id": "a", "name": "   ", "system_prompt": "p"}], "persona name must be 1-40 characters"),
    ([{"id": "a", "name": "n" * 41, "system_prompt": "p"}], "persona name must be 1-40 characters"),
    ([{"id": "a", "name": None, "system_prompt": "p"}], "persona name must be 1-40 characters"),
    ([{"id": "a", "name": "A", "system_prompt": ""}], "persona system_prompt must be 1-4000 characters"),
    ([{"id": "a", "name": "A", "system_prompt": "p" * 4001}],
     "persona system_prompt must be 1-4000 characters"),
    ([{"id": "a", "name": "A", "system_prompt": "p"}, {"id": "a", "name": "B", "system_prompt": "q"}],
     "duplicate persona id a"),
    ([{"id": f"p{i}", "name": "A", "system_prompt": "p"} for i in range(31)],
     "at most 30 personas are allowed"),
])
def test_put_invalid_personas_returns_400_and_saves_nothing(settings_client, personas, detail):
    settings.ensure_settings()
    before = _file()
    response = settings_client.put("/api/settings", json={"personas": personas})
    assert response.status_code == 400
    assert response.json() == {"detail": detail}
    assert _file() == before


def test_chairman_with_persona_rejected_in_preset(settings_client):
    settings.ensure_settings()
    preset = _preset()
    preset["chairman"]["persona_id"] = "skeptic"
    response = settings_client.put("/api/settings", json={"presets": [preset], "default_preset_id": "p1"})
    assert response.status_code == 400
    assert response.json() == {"detail": "chairman cannot have a persona"}
    # persona_id null on the chairman is fine
    preset["chairman"]["persona_id"] = None
    assert settings_client.put(
        "/api/settings", json={"presets": [preset], "default_preset_id": "p1"}
    ).status_code == 200


# --- preset cleanup ---

def test_put_presets_with_unknown_persona_is_cleaned(settings_client):
    settings.ensure_settings()
    body = settings_client.put("/api/settings", json={
        "presets": [_preset(("skeptic", "gone"))], "default_preset_id": "p1",
    }).json()
    members = body["presets"][0]["members"]
    assert [m["persona_id"] for m in members] == ["skeptic", None]
    assert [m["persona_id"] for m in _file()["presets"][0]["members"]] == ["skeptic", None]


def test_deleting_a_persona_clears_preset_refs(settings_client):
    settings.ensure_settings()
    settings_client.put("/api/settings", json={
        "presets": [_preset(("skeptic", "engineer")), _preset(("engineer", None), "p2")],
        "default_preset_id": "p1",
    })
    body = settings_client.put("/api/settings", json={"personas": [SKEPTIC]}).json()
    assert [[m["persona_id"] for m in p["members"]] for p in body["presets"]] == [
        ["skeptic", None], [None, None]
    ]
    saved = _file()
    assert [[m["persona_id"] for m in p["members"]] for p in saved["presets"]] == [
        ["skeptic", None], [None, None]
    ]
    assert saved["personas"] == [SKEPTIC]


def test_put_personas_only_leaves_presets_untouched_when_clean(settings_client):
    _write_file({"personas_seeded": True, "personas": [SKEPTIC]})
    settings_client.put("/api/settings", json={"personas": [SKEPTIC, ENGINEER]})
    # Presets were never saved and need no cleanup: still absent from the file
    assert "presets" not in _file()


def test_hand_edited_stale_ref_reads_as_no_persona():
    _write_file({"personas_seeded": True, "personas": [], "presets": [_preset(("skeptic", None))],
                 "default_preset_id": "p1"})
    full = settings.get_settings()
    assert full["presets"][0]["members"][0]["persona_id"] is None
    members, _chairman = settings.default_council()
    assert members[0]["persona_id"] is None


# --- labels and snapshot ---

def test_labels_with_personas():
    labels = make_member_labels(
        ["a/x", "a/x", "a/x", "a/x", "b/y"],
        ["Skeptic", "Engineer", None, "Skeptic", None],
    )
    # Same model with two personas: no suffix; same model + same persona: #2
    assert labels == ["x - Skeptic", "x - Engineer", "x", "x - Skeptic #2", "y"]


def test_labels_without_personas_unchanged():
    assert make_member_labels(["a/x", "a/x"], [None, None]) == ["x", "x #2"]
    assert make_member_labels(["a/x", "a/x"]) == ["x", "x #2"]


def test_build_council_snapshot_includes_persona():
    members = [
        {"provider": "a", "model": "a/x", "persona_id": "skeptic"},
        {"provider": "a", "model": "a/x", "persona_id": None},
        {"provider": "a", "model": "a/x", "persona_id": "missing"},
    ]
    snapshot = build_council(members, {"provider": "c", "model": "c/z"}, [SKEPTIC])
    assert snapshot["members"] == [
        {"id": "m1", "provider": "a", "model": "a/x", "label": "x - Skeptic", "persona_id": "skeptic",
         "persona": {"name": "Skeptic", "system_prompt": "Doubt everything."}},
        {"id": "m2", "provider": "a", "model": "a/x", "label": "x", "persona_id": None, "persona": None},
        # Unknown here = no persona (the endpoint rejects it before this point)
        {"id": "m3", "provider": "a", "model": "a/x", "label": "x #2", "persona_id": None, "persona": None},
    ]
    # The chairman has no persona
    assert snapshot["chairman"] == {"provider": "c", "model": "c/z", "label": "z"}


# --- Stage 1 system composition ---

@pytest.mark.parametrize("answer_length, length_prompt", [
    ("off", None),
    ("normal", council.STAGE1_NORMAL_INSTRUCTION),
    ("tight", council.STAGE1_TIGHT_INSTRUCTION),
])
def test_stage1_member_system(answer_length, length_prompt):
    with_persona = {"id": "m1", "persona": {"name": "Skeptic", "system_prompt": "Doubt everything."}}
    without = {"id": "m2", "persona": None}
    legacy = {"id": "m3"}  # snapshots saved before stage 6
    if length_prompt is None:
        assert council.stage1_member_system(with_persona, answer_length) == "Doubt everything."
    else:
        assert council.stage1_member_system(with_persona, answer_length) == (
            "Doubt everything.\n\n" + length_prompt
        )
    assert council.stage1_member_system(without, answer_length) == length_prompt
    assert council.stage1_member_system(legacy, answer_length) == length_prompt


# --- end to end with fake providers ---

class Recorder:
    """Fake registry: records (stage, model, system, last message) of every call."""

    def __init__(self):
        self.calls = []

    def get_provider(self, member, key_mode=None):
        return FakeProvider(self), member["model"], None

    def of(self, kind):
        return [c for c in self.calls if c["kind"] == kind]


class FakeProvider:
    def __init__(self, recorder):
        self.recorder = recorder

    async def stream(self, model, messages, system=None, *, timeout):
        last = messages[-1]["content"]
        if "evaluating different responses" in last:
            kind, text = "rank", "FINAL RANKING:\n1. Response A\n2. Response B\n3. Response C"
        elif "Generate a very short title" in last:
            kind, text = "title", "Title"
        elif "Chairman of an LLM Council" in last:
            kind, text = "chair", "final"
        else:
            # Answers carry no model or persona text, so a leak in Stage 2 shows up
            kind, text = "answer", f"plain answer {len(self.recorder.calls)}"
        self.recorder.calls.append({"kind": kind, "model": model, "system": system, "prompt": last})
        await asyncio.sleep(0)
        yield Delta(text)
        yield Usage(1, 2, cost=0.001)


@pytest.fixture
def recorder(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path / "conv"))
    rec = Recorder()
    monkeypatch.setattr(council, "get_provider", rec.get_provider)
    ACTIVE_RUNS.clear()
    yield rec
    ACTIVE_RUNS.clear()


@pytest.fixture
def client(recorder, default_council):
    from backend import main

    default_council(build_members(["p/a", "p/b"]), {"provider": "p", "model": "p/chair"})
    settings.update_settings({"personas_seeded": True, "personas": [SKEPTIC, ENGINEER]})
    return TestClient(main.app)


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def _new(client):
    return client.post("/api/conversations", json={}).json()["id"]


COUNCIL = {
    "members": [
        {"provider": "p", "model": "p/a", "persona_id": "skeptic"},
        {"provider": "p", "model": "p/a", "persona_id": "engineer"},
        {"provider": "p", "model": "p/b"},
    ],
    "chairman": {"provider": "p", "model": "p/chair"},
}


def test_personas_flow_through_the_run(client, recorder):
    settings.update_settings({"answer_length": "tight"})
    conv = _new(client)
    events = _events(client.post(
        f"/api/conversations/{conv}/message/stream", json={"content": "Q?", "council": COUNCIL}
    ))
    assert events[-1]["type"] == "complete"

    # Stage 1: persona prompt first, then the length instruction
    tight = council.STAGE1_TIGHT_INSTRUCTION
    systems = sorted(c["system"] for c in recorder.of("answer"))
    assert systems == sorted([
        "Doubt everything.\n\n" + tight, "Build it simply.\n\n" + tight, tight,
    ])

    # Stage 2: no system, no persona or model names; anonymous letters only
    ranks = recorder.of("rank")
    assert len(ranks) == 3
    for call in ranks:
        assert call["system"] is None
        for leak in ("Skeptic", "Engineer", "Doubt everything", "Build it simply", "p/a", "p/b", " - "):
            assert leak not in call["prompt"]
        assert "Response A" in call["prompt"] and "Response C" in call["prompt"]

    # Stage 3: labels carry persona names, one note line, no persona for the chairman
    [chair] = recorder.of("chair")
    assert chair["system"] is None
    assert council.CHAIRMAN_PERSONA_NOTE in chair["prompt"]
    assert "(a - Skeptic)" in chair["prompt"] and "(a - Engineer)" in chair["prompt"]
    assert "(b)" in chair["prompt"]

    # The snapshot keeps the persona (reproducible after edits)
    message = storage.get_conversation(conv)["messages"][1]
    members = message["council"]["members"]
    assert [m["label"] for m in members] == ["a - Skeptic", "a - Engineer", "b"]
    assert members[0]["persona"] == {"name": "Skeptic", "system_prompt": "Doubt everything."}
    assert members[2]["persona"] is None
    assert events[0]["metadata"]["council"] == message["council"]


def test_default_preset_personas_are_used(client, recorder, default_council):
    default_council(
        [{"provider": "p", "model": "p/a", "persona_id": "skeptic"}, {"provider": "p", "model": "p/b"}],
        {"provider": "p", "model": "p/chair"},
    )
    settings.update_settings({"answer_length": "off"})
    conv = _new(client)
    _events(client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?"}))
    by_model = {c["model"]: c["system"] for c in recorder.of("answer")}
    assert by_model == {"p/a": "Doubt everything.", "p/b": None}


def test_no_persona_means_no_chairman_note(client, recorder):
    conv = _new(client)
    _events(client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?"}))
    [chair] = recorder.of("chair")
    assert council.CHAIRMAN_PERSONA_NOTE not in chair["prompt"]


def test_persona_edit_after_run_does_not_change_saved_message(client, recorder):
    conv = _new(client)
    _events(client.post(
        f"/api/conversations/{conv}/message/stream", json={"content": "Q?", "council": COUNCIL}
    ))
    client.put("/api/settings", json={"personas": [{**SKEPTIC, "name": "Doubter"}]})
    members = storage.get_conversation(conv)["messages"][1]["council"]["members"]
    assert members[0]["label"] == "a - Skeptic"


@pytest.mark.parametrize("bad, detail", [
    ({"members": [{"provider": "p", "model": "p/a", "persona_id": "nobody"},
                  {"provider": "p", "model": "p/b"}],
      "chairman": {"provider": "p", "model": "p/chair"}}, "unknown persona: nobody"),
    ({"members": [{"provider": "p", "model": "p/a"}, {"provider": "p", "model": "p/b"}],
      "chairman": {"provider": "p", "model": "p/chair", "persona_id": "skeptic"}},
     "chairman cannot have a persona"),
])
def test_bad_persona_in_request_is_rejected_before_saving(client, recorder, bad, detail):
    conv = _new(client)
    response = client.post(f"/api/conversations/{conv}/message/stream", json={"content": "Q?", "council": bad})
    assert response.status_code == 400
    assert response.json() == {"detail": detail}
    assert storage.get_conversation(conv)["messages"] == []
    assert recorder.calls == []


# --- Stage 2 plan (unit) ---

def test_stage2_plan_has_no_persona():
    members = build_council(
        [{"provider": "a", "model": "a/x", "persona_id": "skeptic"},
         {"provider": "a", "model": "a/x", "persona_id": "engineer"}],
        {"provider": "c", "model": "c/z"},
        [SKEPTIC, ENGINEER],
    )["members"]
    stage1 = [
        {"member_id": "m1", "content": "one", "error": None},
        {"member_id": "m2", "content": "two", "error": None},
    ]
    rankers, label_to_member, messages = council.build_stage2_plan("Q?", stage1, members, random.Random(3))
    assert [r["id"] for r in rankers] == ["m1", "m2"]
    assert sorted(label_to_member.values()) == ["m1", "m2"]
    [message] = messages
    assert message["role"] == "user"
    for leak in ("Skeptic", "Engineer", "Doubt everything", "Build it simply", "x - ", "a/x"):
        assert leak not in message["content"]
