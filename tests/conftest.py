"""Shared test setup: data files in tmp_path, network closed, module state reset."""

import httpx
import pytest

from backend import config, direct_models, exchange_rate, pricing, settings, storage
from backend.providers import check as provider_check


def _no_network(request):
    raise httpx.ConnectError("network disabled in tests", request=request)


def _blocked_sync(self, request):
    raise RuntimeError("network blocked in tests")


async def _blocked_async(self, request):
    raise RuntimeError("network blocked in tests")


@pytest.fixture(autouse=True)
def isolated_data(monkeypatch, tmp_path):
    """Conversations, settings, models.json and catalog cache live in tmp_path; no real HTTP."""
    data = tmp_path / "appdata"
    conversations = str(tmp_path / "conversations")
    # Modules import the paths by name, so patch every copy
    monkeypatch.setattr(config, "DATA_DIR", conversations)
    monkeypatch.setattr(config, "SETTINGS_PATH", str(data / "settings.json"))
    monkeypatch.setattr(config, "MODELS_PATH", str(data / "models.json"))
    monkeypatch.setattr(config, "OPENROUTER_CATALOG_PATH", str(data / "openrouter_models.json"))
    monkeypatch.setattr(storage, "DATA_DIR", conversations)
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(data / "settings.json"))
    monkeypatch.setattr(settings, "_cache", None)
    monkeypatch.setattr(settings, "_cache_key", None)
    monkeypatch.setattr(settings, "_warned_key", None)
    monkeypatch.setattr(settings, "_warned", set())
    monkeypatch.setattr(direct_models, "MODELS_PATH", str(data / "models.json"))
    monkeypatch.setattr(direct_models, "_cache", None)
    monkeypatch.setattr(direct_models, "_cache_key", None)
    monkeypatch.setattr(pricing, "CATALOG_PATH", str(data / "openrouter_models.json"))
    monkeypatch.setattr(pricing, "_catalog", None)
    monkeypatch.setattr(pricing, "_last_failure", None)
    monkeypatch.setattr(pricing, "_prefetch", None)
    monkeypatch.setattr(pricing, "_transport", httpx.MockTransport(_no_network))
    monkeypatch.setattr(exchange_rate, "_transport", httpx.MockTransport(_no_network))
    monkeypatch.setattr(provider_check, "_transport", httpx.MockTransport(_no_network))
    monkeypatch.setattr(exchange_rate, "_current", None)
    monkeypatch.setattr(exchange_rate, "_fresh", False)
    # Any real httpx transport fails (MockTransport does not go through these)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _blocked_sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _blocked_async)
    # Records name the provider actually called; keep it independent of .env.
    # With no settings file the key mode falls back to config.KEY_MODE (the
    # first-run default), so this also fixes settings.get_key_mode()
    monkeypatch.setattr(config, "KEY_MODE", "openrouter")
    return data


@pytest.fixture
def default_council():
    """Set the default preset (used when a message has no council) from members and a chairman."""
    def set_council(members, chairman):
        settings.update_settings({
            "presets": [{
                "id": "p1",
                "name": "Test",
                "members": [
                    {"provider": m["provider"], "model": m["model"], "persona_id": m.get("persona_id")}
                    for m in members
                ],
                "chairman": {"provider": chairman["provider"], "model": chairman["model"]},
            }],
            "default_preset_id": "p1",
        })
    return set_council
