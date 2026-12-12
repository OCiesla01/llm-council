"""Registry routing and /api/providers/status (no network access)."""

import pytest
from fastapi.testclient import TestClient

from backend import config, settings
from backend.config import build_members, CHAIRMAN, PROVIDERS
from backend.providers.anthropic import AnthropicProvider
from backend.providers.openai_compat import OpenAICompatProvider
from backend.providers.registry import get_provider

ALL_KEY_VARS = [info["env"] for info in PROVIDERS.values()]


@pytest.fixture
def keys(monkeypatch):
    """Clear every key, then set the given ones to fake values."""
    for var in ALL_KEY_VARS:
        monkeypatch.delenv(var, raising=False)

    def set_keys(**values):
        for var, value in values.items():
            monkeypatch.setenv(var, value)
    return set_keys


def _member(model):
    return build_members([model])[0]


def test_openrouter_mode_uses_openrouter_id(keys):
    keys(OPENROUTER_API_KEY="or-fake")
    for model in ["anthropic/claude-opus-5.5", "x-ai/grok-4.7", "unknown/thing"]:
        provider, model_id, error = get_provider(_member(model), "openrouter")
        assert error is None
        assert isinstance(provider, OpenAICompatProvider)
        assert provider.base_url == PROVIDERS["openrouter"]["base_url"]
        assert provider.send_include_usage is False
        assert model_id == model


def test_openrouter_mode_without_key(keys):
    keys(OPENAI_API_KEY="sk-fake")
    assert get_provider(_member("openai/gpt-6.2-sol"), "openrouter") == (
        None, "openai/gpt-6.2-sol", "No API key for openrouter",
    )


@pytest.mark.parametrize("model, provider_name, model_id", [
    ("openai/gpt-6.2-sol", "openai", "gpt-6.2-sol"),
    ("google/gemini-4-neon", "google", "gemini-4-neon"),
    ("x-ai/grok-4.7", "xai", "grok-4.7"),
    ("deepseek/deepseek-v4.1-flash-1017", "deepseek", "deepseek-flash"),
    ("z-ai/glm-5.4", "zai", "glm-5.4"),
    ("moonshotai/kimi-k3.1-pro", "moonshot", "kimi-k3.1-pro"),
])
def test_direct_mode_openai_compatible(keys, model, provider_name, model_id):
    keys(**{PROVIDERS[provider_name]["env"]: "fake"})
    provider, got_model, error = get_provider(_member(model), "direct")
    assert error is None
    assert isinstance(provider, OpenAICompatProvider)
    assert provider.base_url == PROVIDERS[provider_name]["base_url"].rstrip("/")
    assert provider.send_include_usage == PROVIDERS[provider_name]["send_include_usage"]
    assert got_model == model_id


def test_direct_mode_anthropic_for_chairman(keys):
    keys(ANTHROPIC_API_KEY="fake")
    provider, model_id, error = get_provider(CHAIRMAN, "direct")
    assert error is None
    assert isinstance(provider, AnthropicProvider)
    assert model_id == "claude-opus-5-5"


def test_direct_mode_no_mixing_with_openrouter_key(keys):
    keys(OPENROUTER_API_KEY="or-fake")
    for member in build_members(["openai/gpt-6.2-sol", "anthropic/claude-opus-5.5", "z-ai/glm-5.4"]):
        provider, _model, error = get_provider(member, "direct")
        assert provider is None
        assert error == f"No API key for {member['provider']}"


def test_direct_mode_unknown_provider(keys):
    keys(OPENROUTER_API_KEY="or-fake")
    provider, _model, error = get_provider(_member("mistralai/some-model"), "direct")
    assert provider is None
    assert error == "Unknown provider mistralai"


def test_default_key_mode_comes_from_settings(keys, monkeypatch):
    keys(OPENROUTER_API_KEY="or-fake")
    # No settings file yet: KEY_MODE from the environment is the first-run default
    monkeypatch.setattr(config, "KEY_MODE", "direct")
    assert get_provider(_member("openai/gpt-6.2-sol"))[2] == "No API key for openai"
    # Once saved, settings.json wins
    settings.update_settings({"key_mode": "openrouter"})
    assert get_provider(_member("openai/gpt-6.2-sol"))[2] is None
    settings.update_settings({"key_mode": "direct"})
    assert get_provider(_member("openai/gpt-6.2-sol"))[2] == "No API key for openai"


def test_empty_key_counts_as_missing(keys):
    keys(OPENAI_API_KEY="   ")
    assert get_provider(_member("openai/gpt-6.2-sol"), "direct")[2] == "No API key for openai"


def test_providers_status_endpoint_never_leaks_keys(keys, monkeypatch):
    from backend import main

    secrets = {
        "OPENROUTER_API_KEY": "sk-or-v1-supersecret-aaaa",
        "ANTHROPIC_API_KEY": "sk-ant-supersecret-bbbb",
        "MOONSHOT_API_KEY": "sk-moon-supersecret-cccc",
    }
    keys(**secrets)
    settings.update_settings({"key_mode": "direct"})

    response = TestClient(main.app).get("/api/providers/status")
    assert response.status_code == 200
    body = response.json()
    assert body["key_mode"] == "direct"
    assert body["providers"] == [
        {"provider": "openrouter", "key_set": True},
        {"provider": "openai", "key_set": False},
        {"provider": "anthropic", "key_set": True},
        {"provider": "google", "key_set": False},
        {"provider": "xai", "key_set": False},
        {"provider": "deepseek", "key_set": False},
        {"provider": "zai", "key_set": False},
        {"provider": "moonshot", "key_set": True},
    ]
    for value in secrets.values():
        assert value not in response.text
        assert value[:8] not in response.text
        assert value[-4:] not in response.text
