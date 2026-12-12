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
    )
    assert list(message) == [
        "role", "status", "error", "council", "stage1", "stage2", "stage2_skipped",
        "stage3", "label_to_member", "aggregate_rankings",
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
