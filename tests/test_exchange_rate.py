"""settings.json helper and the NBP USD/PLN rate (mock transport only)."""

import asyncio
import json
import os

import httpx
import pytest

from backend import exchange_rate, settings

NBP_OK = {
    "table": "A", "currency": "dolar amerykański", "code": "USD",
    "rates": [{"no": "240/A/NBP/2026", "effectiveDate": "2026-12-11", "mid": 3.6512}],
}


class NBP:
    def __init__(self, status=200, body=None, error=None):
        self.status = status
        self.body = NBP_OK if body is None else body
        self.error = error
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error(request)
        return httpx.Response(self.status, json=self.body)


def _transport(server):
    return httpx.MockTransport(server)


# --- settings.json ---

def test_settings_missing_file_is_empty(isolated_data):
    assert settings.load_settings() == {}


def test_update_settings_keeps_unknown_keys(isolated_data):
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w") as f:
        json.dump({"theme": "dark", "personas": [{"id": "p1"}]}, f)
    saved = settings.update_settings({"exchange_rate": {"rate": 4.0}})
    assert saved == {"theme": "dark", "personas": [{"id": "p1"}], "exchange_rate": {"rate": 4.0}}
    assert settings.load_settings() == saved
    # Atomic write leaves no temp files
    assert sorted(os.listdir(os.path.dirname(settings.SETTINGS_PATH))) == ["settings.json"]


def test_update_settings_never_overwrites_unreadable_file(isolated_data):
    os.makedirs(os.path.dirname(settings.SETTINGS_PATH), exist_ok=True)
    with open(settings.SETTINGS_PATH, "w") as f:
        f.write("{broken")
    assert settings.load_settings() == {}
    with pytest.raises(ValueError):
        settings.update_settings({"exchange_rate": {"rate": 4.0}})
    with open(settings.SETTINGS_PATH) as f:
        assert f.read() == "{broken"


# --- NBP rate ---

def test_refresh_success_saves_rate(isolated_data):
    server = NBP()
    result = asyncio.run(exchange_rate.refresh_rate(_transport(server)))
    assert result["rate"] == 3.6512
    assert result["effective_date"] == "2026-12-11"
    assert result["fetched_at"]
    assert {k: result[k] for k in ("base", "quote", "stale", "source")} == {
        "base": "USD", "quote": "PLN", "stale": False, "source": "NBP",
    }
    assert "error" not in result
    assert str(server.requests[0].url) == exchange_rate.NBP_URL
    assert settings.load_settings()["exchange_rate"] == {
        "rate": 3.6512, "effective_date": "2026-12-11", "fetched_at": result["fetched_at"],
    }
    assert asyncio.run(exchange_rate.get_rate()) == result


def test_get_rate_before_any_fetch(isolated_data):
    assert asyncio.run(exchange_rate.get_rate()) == {
        "base": "USD", "quote": "PLN", "rate": None, "effective_date": None,
        "fetched_at": None, "stale": True, "source": "NBP",
    }


def test_saved_rate_is_stale_until_fetched(isolated_data):
    settings.update_settings({"exchange_rate": {
        "rate": 3.9, "effective_date": "2026-11-30", "fetched_at": "2026-11-30T10:00:00+00:00",
    }})
    result = asyncio.run(exchange_rate.get_rate())
    assert result["rate"] == 3.9 and result["effective_date"] == "2026-11-30"
    assert result["stale"] is True


@pytest.mark.parametrize("server, error", [
    (NBP(status=404), "HTTP 404 Not Found"),
    (NBP(error=lambda request: httpx.ConnectTimeout("slow", request=request)), "Timeout"),
    (NBP(error=lambda request: httpx.ConnectError("down", request=request)), "Connection error"),
    (NBP(body={"rates": []}), "Invalid response from NBP"),
    (NBP(body={"rates": [{"mid": "x", "effectiveDate": "2026-12-11"}]}), "Invalid response from NBP"),
    (NBP(body={"rates": [{"mid": 3.6, "effectiveDate": "yesterday"}]}), "Invalid response from NBP"),
])
def test_refresh_failure_returns_last_saved_rate(isolated_data, server, error):
    settings.update_settings({"theme": "light", "exchange_rate": {
        "rate": 3.9, "effective_date": "2026-11-30", "fetched_at": "2026-11-30T10:00:00+00:00",
    }})
    result = asyncio.run(exchange_rate.refresh_rate(_transport(server)))
    assert result == {
        "base": "USD", "quote": "PLN", "rate": 3.9, "effective_date": "2026-11-30",
        "fetched_at": "2026-11-30T10:00:00+00:00", "stale": True, "source": "NBP", "error": error,
    }
    # Nothing overwritten
    assert settings.load_settings()["exchange_rate"]["rate"] == 3.9
    assert settings.load_settings()["theme"] == "light"


def test_failure_after_success_marks_stale(isolated_data):
    asyncio.run(exchange_rate.refresh_rate(_transport(NBP())))
    result = asyncio.run(exchange_rate.refresh_rate(_transport(NBP(status=500))))
    assert result["rate"] == 3.6512 and result["stale"] is True
    assert result["error"] == "HTTP 500 Internal Server Error"
    assert asyncio.run(exchange_rate.get_rate())["stale"] is True


def test_refresh_without_saved_rate_fails_cleanly(isolated_data):
    # conftest transport refuses every request
    result = asyncio.run(exchange_rate.refresh_rate())
    assert result["rate"] is None and result["stale"] is True
    assert result["error"] == "Connection error"


# --- endpoints ---

@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from backend import main

    return TestClient(main.app)


def test_exchange_rate_endpoints(isolated_data, client, monkeypatch):
    assert client.get("/api/exchange-rate").json()["stale"] is True
    monkeypatch.setattr(exchange_rate, "_transport", _transport(NBP()))
    response = client.post("/api/exchange-rate/refresh")
    assert response.status_code == 200
    assert response.json()["rate"] == 3.6512 and response.json()["stale"] is False
    assert client.get("/api/exchange-rate").json()["rate"] == 3.6512

    monkeypatch.setattr(exchange_rate, "_transport", _transport(NBP(status=503)))
    response = client.post("/api/exchange-rate/refresh")
    assert response.status_code == 200
    body = response.json()
    assert body["rate"] == 3.6512 and body["stale"] is True
    assert body["error"] == "HTTP 503 Service Unavailable"


def test_startup_fetches_rate_in_background(isolated_data, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend import direct_models, main, storage

    monkeypatch.setattr(storage, "DATA_DIR", str(tmp_path / "conversations"))
    server = NBP()
    monkeypatch.setattr(exchange_rate, "_transport", _transport(server))
    with TestClient(main.app) as client:
        for _ in range(100):
            if server.requests and client.get("/api/exchange-rate").json()["stale"] is False:
                break
            asyncio.run(asyncio.sleep(0.01))
        assert client.get("/api/exchange-rate").json()["rate"] == 3.6512
    assert len(server.requests) == 1
    # models.json created from the seed on startup
    assert os.path.exists(direct_models.MODELS_PATH)
