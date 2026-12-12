"""Settings, /api/settings, /api/models and /api/providers/check (mocks only, no network)."""

import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import config, direct_models, pricing, settings
from backend.config import PROVIDERS
from backend.providers import check as provider_check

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


@pytest.fixture
def client():
    from backend import main
    return TestClient(main.app)


def _file():
    with open(settings.SETTINGS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _write_file(data):
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _preset(preset_id="p1", name="Mine", models=("a/x", "b/y"), chairman="c/z"):
    return {
        "id": preset_id,
        "name": name,
        "members": [{"provider": m.split("/")[0], "model": m, "persona_id": None} for m in models],
        "chairman": {"provider": chairman.split("/")[0], "model": chairman},
    }


# --- seed and migration ---

def test_first_run_seed_takes_key_mode_from_env_and_keeps_other_keys(monkeypatch):
    monkeypatch.setattr(config, "KEY_MODE", "direct")
    rate = {"rate": 3.9, "effective_date": "2026-12-11", "fetched_at": "x"}
    _write_file({"exchange_rate": rate, "custom": 1})

    full = settings.ensure_settings()

    saved = _file()
    assert saved["key_mode"] == "direct"
    assert saved["exchange_rate"] == rate and saved["custom"] == 1
    assert saved["currency"] == "USD" and saved["theme"] is None
    assert saved["personas"] == settings.STARTER_PERSONAS and saved["personas_seeded"] is True
    assert saved["answer_length"] == "normal"
    assert saved["default_preset_id"] == "p1"
    [preset] = saved["presets"]
    assert preset["id"] == "p1" and preset["name"] == "Default"
    assert [m["model"] for m in preset["members"]] == [m["model"] for m in config.COUNCIL_MEMBERS]
    assert preset["members"][2] == {"provider": "google", "model": "google/gemini-4-neon", "persona_id": None}
    assert preset["chairman"] == {"provider": "anthropic", "model": "anthropic/claude-opus-5.5"}
    assert full == saved


def test_after_first_run_settings_win_over_env(monkeypatch):
    monkeypatch.setattr(config, "KEY_MODE", "direct")
    settings.ensure_settings()
    # The env var changes later: the saved key mode stays
    monkeypatch.setattr(config, "KEY_MODE", "openrouter")
    settings.ensure_settings()
    assert settings.get_key_mode() == "direct"
    assert _file()["key_mode"] == "direct"


def test_seed_only_adds_missing_keys():
    _write_file({"key_mode": "direct", "currency": "PLN", "presets": [_preset()], "default_preset_id": "p1"})
    settings.ensure_settings()
    saved = _file()
    assert saved["key_mode"] == "direct" and saved["currency"] == "PLN"
    assert saved["presets"] == [_preset()]
    assert saved["theme"] is None
    assert [p["id"] for p in saved["personas"]] == ["skeptic", "engineer", "marketer", "user_advocate"]
    assert saved["answer_length"] == "normal"


def test_seed_keeps_saved_answer_length():
    _write_file({"answer_length": "off"})
    settings.ensure_settings()
    assert _file()["answer_length"] == "off"
    assert settings.get_answer_length() == "off"


def test_invalid_stored_values_fall_back_to_defaults():
    _write_file({"key_mode": "both", "presets": [{"id": "x"}], "default_preset_id": "nope", "theme": "blue"})
    full = settings.get_settings()
    assert full["key_mode"] == "openrouter"
    assert full["theme"] is None
    assert full["presets"][0]["id"] == "p1" and full["default_preset_id"] == "p1"
    # The file is not rewritten by a read
    assert _file()["key_mode"] == "both"


@pytest.mark.parametrize("stored", ["short", None, 3, ["tight"]])
def test_invalid_stored_answer_length_falls_back_to_normal(stored):
    _write_file({"answer_length": stored})
    assert settings.get_settings()["answer_length"] == "normal"
    assert settings.get_answer_length() == "normal"


def test_unreadable_file_is_not_overwritten():
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w", encoding="utf-8") as f:
        f.write("{broken")
    with pytest.raises(Exception):
        settings.ensure_settings()
    with open(settings.SETTINGS_PATH, encoding="utf-8") as f:
        assert f.read() == "{broken"


def test_hand_edit_is_picked_up():
    settings.ensure_settings()
    assert settings.get_key_mode() == "openrouter"
    data = _file()
    data["key_mode"] = "direct"
    data["padding"] = "x" * 10  # size differs even if mtime does not
    _write_file(data)
    assert settings.get_key_mode() == "direct"


# --- GET / PUT /api/settings ---

def test_get_settings_returns_full_settings(client):
    body = client.get("/api/settings").json()
    assert set(body) >= {
        "key_mode", "currency", "theme", "presets", "default_preset_id", "personas", "answer_length"
    }
    assert body["answer_length"] == "normal"
    assert body["key_mode"] == "openrouter"
    assert len(body["presets"][0]["members"]) == 7


def test_put_partial_update(client):
    settings.update_settings({"exchange_rate": {"rate": 4.0}})
    response = client.put("/api/settings", json={
        "key_mode": "direct", "currency": "PLN", "theme": "dark",
        "presets": [_preset("p1"), _preset("p2", "Cheap", ("a/x", "a/x", "b/y"))],
        "default_preset_id": "p2",
        "personas": [{"id": "s1", "name": "Sceptic", "system_prompt": "..."}],
        # Read-only: ignored
        "exchange_rate": {"rate": 99},
    })
    assert response.status_code == 200
    body = response.json()
    assert body["key_mode"] == "direct" and body["currency"] == "PLN" and body["theme"] == "dark"
    assert body["default_preset_id"] == "p2"
    assert [p["id"] for p in body["presets"]] == ["p1", "p2"]
    assert body["personas"][0]["name"] == "Sceptic"
    assert body["exchange_rate"] == {"rate": 4.0}
    assert _file()["exchange_rate"] == {"rate": 4.0}
    assert settings.get_key_mode() == "direct"

    # theme null = follow the system; other keys stay
    body = client.put("/api/settings", json={"theme": None}).json()
    assert body["theme"] is None and body["currency"] == "PLN"


def test_put_normalizes_members(client):
    preset = _preset()
    preset["members"][0] = {"provider": " a ", "model": "a/x", "label": "ignored"}
    body = client.put("/api/settings", json={"presets": [preset], "default_preset_id": "p1"}).json()
    assert body["presets"][0]["members"][0] == {"provider": "a", "model": "a/x", "persona_id": None}


@pytest.mark.parametrize("changes, detail", [
    ({"key_mode": "mixed"}, "key_mode must be openrouter or direct"),
    ({"currency": "EUR"}, "currency must be USD or PLN"),
    ({"theme": "blue"}, "theme must be light, dark or null"),
    ({"personas": {}}, "personas must be a list"),
    ({"presets": []}, "presets must be a non-empty list"),
    ({"presets": [_preset("p1"), _preset("p1")]}, "duplicate preset id p1"),
    ({"presets": [_preset(name=" ")]}, "preset name must be a non-empty string"),
    ({"presets": [_preset(models=("a/x",))]}, "at least 2 members are required"),
    ({"presets": [{**_preset(), "chairman": None}]}, "chairman is required"),
    ({"presets": [{**_preset(), "members": [{"provider": "a", "model": "a/x"}, {"provider": "a", "model": " "}]}]},
     "member model must be a non-empty string"),
    ({"presets": [{**_preset(), "members": [{"provider": "a", "model": "a/x"}, {"model": "b/y"}]}]},
     "member provider must be a non-empty string"),
    ({"presets": [_preset("p9")]}, "default_preset_id must be one of the presets"),
    ({"default_preset_id": "nope"}, "default_preset_id must be one of the presets"),
])
def test_put_invalid_returns_400_and_saves_nothing(client, changes, detail):
    settings.ensure_settings()
    before = _file()
    response = client.put("/api/settings", json=changes)
    assert response.status_code == 400
    assert response.json() == {"detail": detail}
    assert _file() == before


@pytest.mark.parametrize("value", ["off", "normal", "tight"])
def test_put_answer_length(client, value):
    settings.ensure_settings()
    body = client.put("/api/settings", json={"answer_length": value}).json()
    assert body["answer_length"] == value
    assert _file()["answer_length"] == value
    assert settings.get_answer_length() == value


@pytest.mark.parametrize("value", ["short", "", None, 1, "Tight"])
def test_put_invalid_answer_length_returns_400(client, value):
    settings.ensure_settings()
    before = _file()
    response = client.put("/api/settings", json={"answer_length": value})
    assert response.status_code == 400
    assert response.json() == {"detail": "answer_length must be off, normal or tight"}
    assert _file() == before


def test_put_body_must_be_an_object(client):
    response = client.put("/api/settings", json=["key_mode"])
    assert response.status_code == 400


def test_put_against_corrupt_file_errors_and_leaves_it(client):
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w", encoding="utf-8") as f:
        f.write("{broken")
    response = client.put("/api/settings", json={"currency": "PLN"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Settings file is unreadable (JSONDecodeError)"}
    with open(settings.SETTINGS_PATH, encoding="utf-8") as f:
        assert f.read() == "{broken"


def test_put_and_exchange_rate_keep_each_others_keys(client):
    import asyncio

    from backend import exchange_rate

    settings.ensure_settings()
    assert client.put("/api/settings", json={"currency": "PLN", "theme": "dark"}).status_code == 200

    nbp = {"table": "A", "code": "USD",
           "rates": [{"no": "1/A/NBP/2026", "effectiveDate": "2026-12-11", "mid": 3.65}]}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=nbp))
    asyncio.run(exchange_rate.refresh_rate(transport))
    saved = _file()
    assert saved["currency"] == "PLN" and saved["theme"] == "dark"
    assert saved["exchange_rate"]["rate"] == 3.65

    body = client.put("/api/settings", json={"currency": "USD"}).json()
    saved = _file()
    assert saved["currency"] == "USD" and saved["theme"] == "dark"
    assert saved["exchange_rate"]["rate"] == 3.65
    assert body["exchange_rate"]["rate"] == 3.65


def test_invalid_key_warning_printed_once_per_file_version(capsys):
    _write_file({"theme": "blue"})
    for _ in range(3):
        settings.get_settings()
    assert capsys.readouterr().out.count("invalid theme") == 1
    # A new file version warns again
    _write_file({"theme": "blue", "padding": "xxxx"})
    settings.get_settings()
    settings.get_settings()
    assert capsys.readouterr().out.count("invalid theme") == 1


# --- /api/models ---

CATALOG = {"data": [
    {"id": "openai/gpt-6.2-sol", "name": "OpenAI: GPT-6.2 Sol",
     "pricing": {"prompt": "0.000002", "completion": "0.00001"}},
    {"id": "meta/llama:free", "name": "Llama (free)", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "meta/llama", "pricing": {"prompt": "0.0000001", "completion": "0.0000002"}},
    {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
]}


def test_parse_catalog_keeps_names():
    parsed = pricing.parse_catalog(CATALOG)
    assert parsed["openai/gpt-6.2-sol"]["name"] == "OpenAI: GPT-6.2 Sol"
    assert "name" not in parsed["meta/llama"]


def _catalog_server(monkeypatch, status=200):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(status, json=CATALOG)

    monkeypatch.setattr(pricing, "_transport", httpx.MockTransport(handler))
    return requests


def test_models_openrouter_mode(client, keys, monkeypatch):
    keys(OPENROUTER_API_KEY="or-fake")
    requests = _catalog_server(monkeypatch)
    body = client.get("/api/models").json()
    assert len(requests) == 1
    assert body["key_mode"] == "openrouter"
    ids = [m["id"] for m in body["models"]]
    # Base ids first, variants after; unpriced models left out
    assert ids == ["meta/llama", "openai/gpt-6.2-sol", "meta/llama:free"]
    gpt = body["models"][1]
    assert gpt == {
        "id": "openai/gpt-6.2-sol", "name": "OpenAI: GPT-6.2 Sol", "provider": "openai",
        "direct_id": "gpt-6.2-sol", "input_usd_per_mtok": 2.0, "output_usd_per_mtok": 10.0,
        "available": True, "reason": None,
    }
    llama = body["models"][0]
    assert llama["name"] == "meta/llama" and llama["direct_id"] is None
    assert llama["input_usd_per_mtok"] == 0.1
    # Catalog cached: a second call makes no request
    client.get("/api/models")
    assert len(requests) == 1


def test_models_openrouter_mode_without_key(client, keys, monkeypatch):
    keys()
    _catalog_server(monkeypatch)
    models = client.get("/api/models").json()["models"]
    assert all(m["available"] is False and m["reason"] == "no_openrouter_key" for m in models)


def test_models_catalog_missing_falls_back(client, keys, default_council):
    keys(OPENROUTER_API_KEY="or-fake")
    default_council(
        [{"provider": "mistral", "model": "mistral/big"}, {"provider": "openai", "model": "openai/gpt-6.2-sol"}],
        {"provider": "anthropic", "model": "anthropic/claude-opus-5.5"},
    )
    # conftest: the catalog fetch fails (no network)
    body = client.get("/api/models").json()
    by_id = {m["id"]: m for m in body["models"]}
    seed_ids = {e["openrouter_id"] for e in direct_models.load_models()["models"]}
    assert set(by_id) == seed_ids | {"mistral/big"}
    assert all(m["input_usd_per_mtok"] is None and m["output_usd_per_mtok"] is None for m in body["models"])
    assert by_id["mistral/big"] == {
        "id": "mistral/big", "name": "big", "provider": "mistral", "direct_id": None,
        "input_usd_per_mtok": None, "output_usd_per_mtok": None, "available": True, "reason": None,
    }
    assert by_id["anthropic/claude-opus-5.5"]["name"] == "Claude Opus 5.5"


def test_models_direct_mode(client, keys, monkeypatch):
    keys(OPENAI_API_KEY="sk-fake", OPENROUTER_API_KEY="or-fake")
    settings.update_settings({"key_mode": "direct"})
    requests = _catalog_server(monkeypatch)
    body = client.get("/api/models").json()
    assert requests == []  # direct mode never needs the catalog
    assert body["key_mode"] == "direct"
    by_id = {m["id"]: m for m in body["models"]}
    assert by_id["openai/gpt-6.2-sol"] == {
        "id": "openai/gpt-6.2-sol", "name": "GPT-6.2 Sol", "provider": "openai",
        "direct_id": "gpt-6.2-sol", "input_usd_per_mtok": 2.0, "output_usd_per_mtok": 10.0,
        "available": True, "reason": None,
    }
    # No mixed mode: the OpenRouter key does not make other vendors available
    others = [m for m in body["models"] if m["provider"] != "openai"]
    assert others and all(m["available"] is False and m["reason"] == "no_key" for m in others)


# --- /api/providers/check ---

SECRETS = {
    "OPENROUTER_API_KEY": "sk-or-v1-supersecret-aaaa",
    "ANTHROPIC_API_KEY": "sk-ant-supersecret-bbbb",
    "OPENAI_API_KEY": "sk-openai-supersecret-cccc",
    "DEEPSEEK_API_KEY": "sk-deep-supersecret-dddd",
}


def test_providers_check(client, keys, monkeypatch):
    keys(**SECRETS)
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.host == "api.openai.com":
            return httpx.Response(401, json={"error": {"message": f"bad key {SECRETS['OPENAI_API_KEY']}"}})
        if request.url.host == "api.deepseek.com":
            raise httpx.ConnectError(f"cannot reach {request.url}", request=request)
        return httpx.Response(200, json={"data": []})

    monkeypatch.setattr(provider_check, "_transport", httpx.MockTransport(handler))
    response = client.post("/api/providers/check")
    assert response.status_code == 200
    results = {r["provider"]: r for r in response.json()["results"]}
    assert list(results) == list(PROVIDERS)
    assert results["openrouter"] == {"provider": "openrouter", "key_set": True, "ok": True, "message": "OK"}
    assert results["anthropic"]["ok"] is True
    assert results["openai"] == {"provider": "openai", "key_set": True, "ok": False, "message": "HTTP 401 Unauthorized"}
    assert results["deepseek"] == {"provider": "deepseek", "key_set": True, "ok": False, "message": "Connection error"}
    assert results["google"] == {"provider": "google", "key_set": False, "ok": None, "message": "no key"}

    # Only providers with a key are called, each once, with its own auth header
    by_host = {r.url.host: r for r in seen}
    assert len(seen) == 4
    assert str(by_host["api.anthropic.com"].url) == "https://api.anthropic.com/v1/models"
    assert by_host["api.anthropic.com"].headers["x-api-key"] == SECRETS["ANTHROPIC_API_KEY"]
    assert "anthropic-version" in by_host["api.anthropic.com"].headers
    assert str(by_host["openrouter.ai"].url) == "https://openrouter.ai/api/v1/key"
    assert by_host["openrouter.ai"].headers["authorization"] == f"Bearer {SECRETS['OPENROUTER_API_KEY']}"
    assert str(by_host["api.openai.com"].url) == "https://api.openai.com/v1/models"
    assert all(r.method == "GET" for r in seen)

    for value in SECRETS.values():
        assert value not in response.text
        assert value[:8] not in response.text
        assert value[-4:] not in response.text
    assert "http" not in json.dumps(response.json()["results"]).lower().replace("http 401", "")


def test_providers_check_timeout(keys, monkeypatch):
    import asyncio

    keys(XAI_API_KEY="xai-fake")
    monkeypatch.setattr(provider_check, "CHECK_TIMEOUT", 0.05)

    async def slow(request):
        await asyncio.sleep(5)
        return httpx.Response(200)

    result = asyncio.run(provider_check.check_providers(httpx.MockTransport(slow)))
    xai = next(r for r in result["results"] if r["provider"] == "xai")
    assert xai == {"provider": "xai", "key_set": True, "ok": False, "message": "Timeout"}


def test_providers_status_key_mode_from_settings(client, keys):
    keys()
    settings.update_settings({"key_mode": "direct"})
    assert client.get("/api/providers/status").json()["key_mode"] == "direct"
