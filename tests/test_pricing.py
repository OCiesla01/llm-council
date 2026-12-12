"""Cost conversion, pricing priority, models.json and the catalog cache (no network)."""

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import direct_models, pricing
from backend.config import direct_model_id
from backend.providers import Usage


def _write_models(path, models, prices_updated=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"prices_updated": prices_updated, "models": models}, f)


def _set_catalog(models, fetched_at=None):
    pricing._catalog = {
        "fetched_at": fetched_at or datetime.now(timezone.utc).isoformat(),
        "models": models,
    }


# --- conversion ---

def test_cost_per_mtok():
    # 4210 in at $3/M + 655 out at $15/M
    assert pricing.cost_per_mtok(4210, 655, 3.0, 15.0) == pytest.approx(0.01263 + 0.009825)
    assert pricing.cost_per_mtok(0, 0, 3.0, 15.0) == 0.0
    assert pricing.cost_per_mtok(1_000_000, 1_000_000, 1.25, 10.0) == pytest.approx(11.25)


def test_cost_per_token():
    assert pricing.cost_per_token(1000, 500, 0.000003, 0.000015) == pytest.approx(0.0105)


def test_cost_is_not_rounded():
    cost = pricing.cost_per_mtok(7, 3, 0.15, 0.6)
    assert cost == pytest.approx(2.85e-06)
    assert round(cost, 4) == 0.0  # would be lost if rounded at storage
    record = pricing.usage_record("m1", 1, "openai", "x", "openai/x", Usage(7, 3, cost=cost))
    assert record["cost_usd"] == cost


# --- priority ---

def test_reported_cost_wins(isolated_data):
    _write_models(direct_models.MODELS_PATH, [
        {"provider": "openai", "id": "x", "openrouter_id": "openai/x", "name": "X",
         "input_usd_per_mtok": 100, "output_usd_per_mtok": 100},
    ])
    _set_catalog({"openai/x": {"prompt": 1.0, "completion": 1.0}})
    assert pricing.price_call("openai", "x", "openai/x", 10, 10, 0.5) == (0.5, "provider")
    # A reported cost counts even without tokens
    assert pricing.price_call("openrouter", "openai/x", "openai/x", None, None, 0.25) == (0.25, "provider")


def test_direct_mode_uses_models_json_before_catalog(isolated_data):
    _write_models(direct_models.MODELS_PATH, [
        {"provider": "anthropic", "id": "claude-x", "openrouter_id": "anthropic/claude.x", "name": "X",
         "input_usd_per_mtok": 5, "output_usd_per_mtok": 25},
    ])
    _set_catalog({"anthropic/claude.x": {"prompt": 1.0, "completion": 1.0}})
    cost, source = pricing.price_call("anthropic", "claude-x", "anthropic/claude.x", 1000, 100, None)
    assert source == "estimated"
    assert cost == pytest.approx((1000 * 5 + 100 * 25) / 1_000_000)


def test_direct_mode_falls_back_to_catalog_when_price_unset(isolated_data):
    # Explicit null price: the seed now has prices, so the unset case is written to models.json
    _write_models(direct_models.MODELS_PATH, [
        {"provider": "anthropic", "id": "claude-opus-5-5", "openrouter_id": "anthropic/claude-opus-5.5", "name": "X",
         "input_usd_per_mtok": None, "output_usd_per_mtok": None},
    ])
    _set_catalog({"anthropic/claude-opus-5.5": {"prompt": 0.000005, "completion": 0.000025}})
    cost, source = pricing.price_call("anthropic", "claude-opus-5-5", "anthropic/claude-opus-5.5", 100, 10, None)
    assert source == "estimated"
    assert cost == pytest.approx(100 * 0.000005 + 10 * 0.000025)


def test_openrouter_mode_ignores_models_json(isolated_data):
    _write_models(direct_models.MODELS_PATH, [
        {"provider": "openrouter", "id": "openai/x", "openrouter_id": "openai/x", "name": "X",
         "input_usd_per_mtok": 100, "output_usd_per_mtok": 100},
    ])
    _set_catalog({"openai/x": {"prompt": 0.000001, "completion": 0.000002}})
    cost, source = pricing.price_call("openrouter", "openai/x", "openai/x", 10, 10, None)
    assert (cost, source) == (pytest.approx(0.00003), "estimated")


def test_unknown_without_prices_or_tokens(isolated_data):
    assert pricing.price_call("openai", "x", "openai/x", 10, 10, None) == (None, "unknown")
    _set_catalog({"openai/x": {"prompt": 0.000001, "completion": 0.000002}})
    assert pricing.price_call("openai", "x", "openai/x", None, None, None) == (None, "unknown")
    assert pricing.price_call("openai", "x", "openai/x", 10, None, None) == (None, "unknown")


def test_usage_record_shape(isolated_data):
    record = pricing.usage_record("m2", 2, "openrouter", "a/b", "a/b", Usage(4210, 655, cost=0.0183, raw={"x": 1}))
    assert record == {
        "member_id": "m2", "stage": 2, "provider": "openrouter", "model": "a/b",
        "input_tokens": 4210, "output_tokens": 655, "cost_usd": 0.0183, "cost_source": "provider",
    }
    assert list(record) == [
        "member_id", "stage", "provider", "model", "input_tokens", "output_tokens",
        "cost_usd", "cost_source",
    ]
    missing = pricing.usage_record("title", "title", "zai", "glm", "z-ai/glm", None)
    assert missing["input_tokens"] is None and missing["output_tokens"] is None
    assert missing["cost_usd"] is None and missing["cost_source"] == "unknown"


def test_reprice_only_fills_missing_costs(isolated_data):
    record = pricing.usage_record("m1", 1, "openrouter", "a/b", "a/b", Usage(10, 20))
    assert record["cost_source"] == "unknown"
    _set_catalog({"a/b": {"prompt": 0.001, "completion": 0.002}})
    priced = pricing.reprice(record, "a/b")
    assert priced["cost_usd"] == pytest.approx(0.05) and priced["cost_source"] == "estimated"
    assert record["cost_source"] == "unknown"  # not mutated
    assert pricing.reprice(priced, "a/b") is priced


# --- models.json ---

def test_seed_copied_when_missing(isolated_data):
    path = direct_models.MODELS_PATH
    assert not os.path.exists(path)
    direct_models.ensure_models_file()
    with open(path) as f:
        copied = json.load(f)
    with open(direct_models.MODELS_SEED_PATH) as f:
        assert copied == json.load(f)
    assert copied["prices_updated"] == "2026-12-12"
    assert all(isinstance(m["input_usd_per_mtok"], (int, float)) and isinstance(m["output_usd_per_mtok"], (int, float))
               for m in copied["models"])


def test_existing_models_file_is_not_overwritten(isolated_data):
    path = direct_models.MODELS_PATH
    _write_models(path, [{"provider": "openai", "id": "mine", "openrouter_id": "openai/gpt-6.2-sol",
                          "name": "Mine", "input_usd_per_mtok": 1, "output_usd_per_mtok": 2}])
    direct_models.ensure_models_file()
    assert direct_model_id("openai/gpt-6.2-sol") == "mine"
    assert direct_models.direct_price("openai", "mine") == (1.0, 2.0)


def test_seed_covers_council_and_keeps_direct_ids(isolated_data):
    from backend.config import COUNCIL_MEMBERS, CHAIRMAN, TITLE_MODEL

    ids = {m["openrouter_id"] for m in direct_models.load_models()["models"]}
    for member in COUNCIL_MEMBERS + [CHAIRMAN, TITLE_MODEL]:
        assert member["model"] in ids
    assert direct_model_id("anthropic/claude-opus-5.5") == "claude-opus-5-5"
    assert direct_model_id("deepseek/deepseek-v4.1-flash-1017") == "deepseek-flash"
    assert direct_model_id("openai/gpt-6.2-sol") == "gpt-6.2-sol"
    assert direct_model_id("unlisted/some-model") == "some-model"
    assert direct_model_id("plain") == "plain"


def test_models_file_edits_are_picked_up(isolated_data):
    path = direct_models.MODELS_PATH
    _write_models(path, [{"provider": "xai", "id": "grok-a", "openrouter_id": "x-ai/grok-4.7",
                          "name": "G", "input_usd_per_mtok": None, "output_usd_per_mtok": None}])
    assert direct_model_id("x-ai/grok-4.7") == "grok-a"
    _write_models(path, [{"provider": "xai", "id": "grok-b", "openrouter_id": "x-ai/grok-4.7",
                          "name": "G", "input_usd_per_mtok": 2, "output_usd_per_mtok": 6}])
    # The new content differs in size, and utime pins mtime to a distinct value
    # so the change is detected even when the filesystem clock is coarse.
    os.utime(path, (1, 1))
    assert direct_model_id("x-ai/grok-4.7") == "grok-b"
    assert direct_models.direct_price("xai", "grok-b") == (2.0, 6.0)


def test_invalid_models_file_falls_back_to_seed(isolated_data):
    path = direct_models.MODELS_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("{broken")
    assert direct_model_id("anthropic/claude-opus-5.5") == "claude-opus-5-5"


def test_direct_price_rejects_invalid_values(isolated_data):
    _write_models(direct_models.MODELS_PATH, [
        {"provider": "openai", "id": "a", "openrouter_id": "openai/a", "input_usd_per_mtok": -1, "output_usd_per_mtok": 1},
        {"provider": "openai", "id": "b", "openrouter_id": "openai/b", "input_usd_per_mtok": "3", "output_usd_per_mtok": 1},
        {"provider": "openai", "id": "c", "openrouter_id": "openai/c", "input_usd_per_mtok": 0, "output_usd_per_mtok": 0},
    ])
    assert direct_models.direct_price("openai", "a") is None
    assert direct_models.direct_price("openai", "b") is None
    assert direct_models.direct_price("openai", "c") == (0.0, 0.0)
    assert direct_models.direct_price("google", "c") is None


# --- OpenRouter catalog ---

CATALOG = {"data": [
    {"id": "openai/x", "pricing": {"prompt": "0.000002", "completion": "0.000008"}},
    {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
    {"id": "broken/y", "pricing": {"prompt": "abc", "completion": "1"}},
    {"id": "noprice/z"},
]}


class CatalogServer:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = CATALOG if body is None else body
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)


def test_parse_catalog_skips_unusable_prices():
    assert pricing.parse_catalog(CATALOG) == {"openai/x": {"prompt": 0.000002, "completion": 0.000008}}
    assert pricing.parse_catalog({"data": None}) == {}
    assert pricing.parse_catalog([]) == {}


def test_catalog_fetched_once_and_cached(isolated_data):
    server = CatalogServer()
    transport = httpx.MockTransport(server)
    catalog = asyncio.run(pricing.ensure_catalog(transport))
    assert catalog["models"] == {"openai/x": {"prompt": 0.000002, "completion": 0.000008}}
    assert len(server.requests) == 1
    request = server.requests[0]
    assert str(request.url) == pricing.CATALOG_URL
    assert "authorization" not in request.headers
    # Saved to disk with fetched_at
    with open(pricing.CATALOG_PATH) as f:
        saved = json.load(f)
    assert saved["models"] == catalog["models"] and saved["fetched_at"]
    # Fresh: no second request
    asyncio.run(pricing.ensure_catalog(transport))
    assert len(server.requests) == 1
    assert pricing.catalog_price("openai/x") == (0.000002, 0.000008)
    assert pricing.catalog_price("openrouter/auto") is None


def test_fresh_cache_file_is_used_without_fetch(isolated_data):
    os.makedirs(os.path.dirname(pricing.CATALOG_PATH), exist_ok=True)
    with open(pricing.CATALOG_PATH, "w") as f:
        json.dump({"fetched_at": datetime.now(timezone.utc).isoformat(),
                   "models": {"a/b": {"prompt": 0.1, "completion": 0.2}}}, f)
    server = CatalogServer()
    asyncio.run(pricing.ensure_catalog(httpx.MockTransport(server)))
    assert server.requests == []
    assert pricing.catalog_price("a/b") == (0.1, 0.2)


def test_stale_cache_is_refreshed(isolated_data):
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    os.makedirs(os.path.dirname(pricing.CATALOG_PATH), exist_ok=True)
    with open(pricing.CATALOG_PATH, "w") as f:
        json.dump({"fetched_at": old, "models": {"a/b": {"prompt": 0.1, "completion": 0.2}}}, f)
    server = CatalogServer()
    asyncio.run(pricing.ensure_catalog(httpx.MockTransport(server)))
    assert len(server.requests) == 1
    assert pricing.catalog_price("openai/x") is not None
    assert pricing.catalog_price("a/b") is None


def test_failed_refresh_keeps_old_catalog_and_backs_off(isolated_data):
    _set_catalog({"a/b": {"prompt": 0.1, "completion": 0.2}},
                 fetched_at=(datetime.now(timezone.utc) - timedelta(days=3)).isoformat())
    server = CatalogServer(status=503)
    transport = httpx.MockTransport(server)
    catalog = asyncio.run(pricing.ensure_catalog(transport))
    assert catalog["models"] == {"a/b": {"prompt": 0.1, "completion": 0.2}}
    assert len(server.requests) == 1
    # No new attempt right after a failure
    asyncio.run(pricing.ensure_catalog(transport))
    assert len(server.requests) == 1
    assert not os.path.exists(pricing.CATALOG_PATH)


def test_failed_first_fetch_gives_none(isolated_data):
    assert asyncio.run(pricing.ensure_catalog()) is None  # conftest transport refuses
    assert pricing.catalog_price("openai/x") is None


def test_catalog_timeout_gives_none(isolated_data, monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    assert asyncio.run(pricing.ensure_catalog(httpx.MockTransport(handler))) is None
