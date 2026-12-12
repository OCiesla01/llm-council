"""Storage: locking, atomic writes and timestamps (local temp directory only)."""

import os
import threading

import pytest
from datetime import datetime

from backend import storage


def test_concurrent_writes_lose_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    storage.create_conversation("c1")

    def add(i):
        storage.add_user_message("c1", f"q{i}")

    threads = [threading.Thread(target=add, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    messages = storage.get_conversation("c1")["messages"]
    assert sorted(m["content"] for m in messages) == sorted(f"q{i}" for i in range(20))
    # No temp files left behind by the atomic writes
    assert os.listdir(tmp_path) == ["c1.json"]
    assert [c["id"] for c in storage.list_conversations()] == ["c1"]


def test_created_at_keeps_the_old_iso_format(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    created_at = storage.create_conversation("c1")["created_at"]
    parsed = datetime.fromisoformat(created_at)
    # Naive UTC like the old datetime.utcnow().isoformat()
    assert parsed.tzinfo is None
    assert "+" not in created_at and not created_at.endswith("Z")


def test_assistant_message_key_order():
    message = storage.build_assistant_message(
        status="complete", error=None, council=None, stage1=[], stage2=[],
        stage2_skipped=False, stage3=None, label_to_member={}, aggregate_rankings=[],
        usage=[], created_at=None,
    )
    assert list(message) == [
        "role", "status", "error", "council", "stage1", "stage2", "stage2_skipped",
        "stage3", "label_to_member", "aggregate_rankings", "usage", "created_at",
    ]


def test_replace_retries_on_permission_error(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "REPLACE_RETRY_DELAY", 0)
    real_replace = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError("held by another process")
        real_replace(src, dst)

    monkeypatch.setattr(storage.os, "replace", flaky)
    storage.create_conversation("c1")
    assert len(calls) == 3
    assert storage.get_conversation("c1")["id"] == "c1"
    assert os.listdir(tmp_path) == ["c1.json"]


def test_replace_gives_up_after_three_attempts(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(storage, "REPLACE_RETRY_DELAY", 0)
    calls = []

    def always_fails(src, dst):
        calls.append(dst)
        raise PermissionError("held by another process")

    monkeypatch.setattr(storage.os, "replace", always_fails)
    with pytest.raises(PermissionError):
        storage.create_conversation("c1")
    assert len(calls) == 3
    # The temp file is removed
    assert os.listdir(tmp_path) == []


# --- usage summary ---

def _rec(cost, source):
    return {"member_id": "m1", "stage": 1, "provider": "openrouter", "model": "a/b",
            "input_tokens": 1, "output_tokens": 1, "cost_usd": cost, "cost_source": source}


def _assistant_with_usage(usage, created_at=None):
    message = storage.build_assistant_message(
        status="complete", error=None, council=None, stage1=[], stage2=[],
        stage2_skipped=False, stage3=None, label_to_member={}, aggregate_rankings=[],
        usage=usage, created_at=created_at,
    )
    if created_at is None:
        del message["created_at"]
    return message


def test_usage_summary_filters_by_month(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    # Mid-month local times, so the local month is certain
    december = datetime(2026, 12, 12, 12, 0).astimezone().isoformat()
    november = datetime(2026, 11, 15, 12, 0).astimezone().isoformat()

    storage.create_conversation("c1")
    storage.add_user_message("c1", "q")
    storage.add_assistant_message("c1", _assistant_with_usage(
        [_rec(0.5, "provider"), _rec(0.25, "estimated"), _rec(None, "unknown")], december))
    storage.add_user_message("c1", "q2")
    storage.add_assistant_message("c1", _assistant_with_usage([_rec(10.0, "provider")], november))

    # Old message: no created_at (conversation date used) and no usage
    conversation = storage.get_conversation("c1")
    conversation["messages"].append({"role": "assistant", "stage3": {"content": "old"}})
    storage.save_conversation(conversation)

    assert storage.usage_summary("2026-12") == {
        "month": "2026-12", "cost_usd": 0.75, "calls": 3, "unknown_calls": 1, "estimated": True,
    }
    assert storage.usage_summary("2026-11") == {
        "month": "2026-11", "cost_usd": 10.0, "calls": 1, "unknown_calls": 0, "estimated": False,
    }
    assert storage.usage_summary("2026-10")["calls"] == 0


def test_usage_summary_uses_conversation_date_without_created_at(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    storage.create_conversation("c1")
    conversation = storage.get_conversation("c1")
    conversation["created_at"] = "2026-06-15T12:00:00"  # naive UTC, as stored
    conversation["messages"] = [
        {"role": "user", "content": "q"},
        _assistant_with_usage([_rec(1.5, "provider")]),
    ]
    storage.save_conversation(conversation)
    assert storage.usage_summary("2026-06")["cost_usd"] == 1.5
    assert storage.usage_summary("2026-07")["calls"] == 0


def test_usage_summary_endpoint_current_month(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import main

    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path))
    storage.create_conversation("c1")
    storage.add_user_message("c1", "q")
    storage.add_assistant_message("c1", _assistant_with_usage(
        [_rec(0.125, "provider")], storage.local_now_iso()))
    body = TestClient(main.app).get("/api/usage/summary").json()
    assert body == {
        "month": datetime.now().astimezone().strftime("%Y-%m"),
        "cost_usd": 0.125, "calls": 1, "unknown_calls": 0, "estimated": False,
    }


def test_local_now_iso_is_timezone_aware():
    assert datetime.fromisoformat(storage.local_now_iso()).tzinfo is not None
