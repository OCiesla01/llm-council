"""Tests for council member configuration and labels."""

from backend.config import (
    make_member_labels,
    build_members,
    default_label,
    COUNCIL_MEMBERS,
    CHAIRMAN,
    TITLE_MODEL,
    provider_for_model,
    direct_model_id,
    KEY_MODE,
)


def test_default_label_is_part_after_slash():
    assert default_label("openai/gpt-6.2-sol") == "gpt-6.2-sol"
    assert default_label("plain-model") == "plain-model"


def test_labels_unique_models_unchanged():
    assert make_member_labels(["a/x", "b/y"]) == ["x", "y"]


def test_labels_duplicate_models_get_suffixes():
    labels = make_member_labels(["a/x", "b/y", "a/x", "a/x"])
    assert labels == ["x", "y", "x #2", "x #3"]


def test_labels_same_name_from_different_providers():
    assert make_member_labels(["a/x", "b/x"]) == ["x", "x #2"]


def test_labels_avoid_collision_with_existing_suffix():
    labels = make_member_labels(["a/x", "a/x #2", "a/x"])
    assert len(set(labels)) == 3


def test_build_members_allows_duplicates():
    members = build_members(["a/x", "a/x"])
    assert members == [
        {"id": "m1", "provider": "a", "model": "a/x", "label": "x"},
        {"id": "m2", "provider": "a", "model": "a/x", "label": "x #2"},
    ]


def test_default_council_shape():
    assert [m["id"] for m in COUNCIL_MEMBERS] == [f"m{i}" for i in range(1, 8)]
    assert COUNCIL_MEMBERS[0]["model"] == "openai/gpt-6.2-sol"
    assert all(set(m) == {"id", "provider", "model", "label"} for m in COUNCIL_MEMBERS)
    assert CHAIRMAN == {
        "provider": "anthropic",
        "model": "anthropic/claude-opus-5.5",
        "label": "claude-opus-5.5",
    }
    assert TITLE_MODEL["provider"] == "deepseek"


def test_members_get_vendor_from_openrouter_prefix():
    assert [m["provider"] for m in COUNCIL_MEMBERS] == [
        "openai", "anthropic", "google", "xai", "deepseek", "zai", "moonshot",
    ]
    assert provider_for_model("unknown/model") == "unknown"


def test_direct_model_id_default_and_overrides():
    assert direct_model_id("openai/gpt-6.2-sol") == "gpt-6.2-sol"
    assert direct_model_id("x-ai/grok-4.7") == "grok-4.7"
    assert direct_model_id("anthropic/claude-opus-5.5") == "claude-opus-5-5"
    assert direct_model_id("deepseek/deepseek-v4.1-flash-1017") == "deepseek-flash"
    assert direct_model_id("plain") == "plain"


def test_key_mode_is_valid():
    assert KEY_MODE in ("openrouter", "direct")
