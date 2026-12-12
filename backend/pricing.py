"""Cost of model calls: usage records, price lookup and the OpenRouter catalog cache."""

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import httpx

from . import direct_models
from .config import OPENROUTER_CATALOG_PATH
from .providers.base import Usage, safe_error_message
from .storage import _write_json

# Public model list (no key); prices are USD per token as strings
CATALOG_URL = "https://openrouter.ai/api/v1/models"
CATALOG_PATH = OPENROUTER_CATALOG_PATH
CATALOG_MAX_AGE = 24 * 3600.0
CATALOG_TIMEOUT = 10.0
# After a failed fetch, do not try again for this long (seconds)
CATALOG_RETRY_AFTER = 300.0

# Tests set a mock transport here; None = real network
_transport: Optional[httpx.AsyncBaseTransport] = None

# In-memory catalog {"fetched_at": ISO, "models": {id: {"prompt", "completion", "name"?}}}
_catalog: Optional[Dict[str, Any]] = None
_last_failure: Optional[float] = None
# In-flight background ensure_catalog() (see prefetch_catalog)
_prefetch: Optional[asyncio.Task] = None

PROVIDER = "provider"
ESTIMATED = "estimated"
UNKNOWN = "unknown"

Stage = Union[int, str]


# --- conversion ---

def cost_per_mtok(input_tokens: int, output_tokens: int, input_usd_per_mtok: float, output_usd_per_mtok: float) -> float:
    """Cost in USD from prices per million tokens (not rounded)."""
    return (input_tokens * input_usd_per_mtok + output_tokens * output_usd_per_mtok) / 1_000_000


def cost_per_token(input_tokens: int, output_tokens: int, input_usd_per_token: float, output_usd_per_token: float) -> float:
    """Cost in USD from prices per token (not rounded)."""
    return input_tokens * input_usd_per_token + output_tokens * output_usd_per_token


# --- OpenRouter catalog ---

def _to_price(value: Any) -> Optional[float]:
    """A catalog price (string or number); None if missing, invalid or negative (variable)."""
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    if price < 0 or price != price:
        return None
    return price


def parse_catalog(payload: Any) -> Dict[str, Dict[str, Any]]:
    """
    Prices (and the display name, when given) per model id from the /models
    response; models without prices are left out.
    """
    models: Dict[str, Dict[str, Any]] = {}
    items = payload.get("data") if isinstance(payload, dict) else None
    for item in items or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        pricing = item.get("pricing") or {}
        if not isinstance(pricing, dict):
            continue
        prompt = _to_price(pricing.get("prompt"))
        completion = _to_price(pricing.get("completion"))
        if prompt is None or completion is None:
            continue
        entry: Dict[str, Any] = {"prompt": prompt, "completion": completion}
        if isinstance(item.get("name"), str) and item["name"].strip():
            entry["name"] = item["name"].strip()
        models[item["id"]] = entry
    return models


def _age_seconds(fetched_at: Any) -> float:
    try:
        then = datetime.fromisoformat(fetched_at)
    except (TypeError, ValueError):
        return float("inf")
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds()


def _load_cache_file() -> Optional[Dict[str, Any]]:
    if not os.path.exists(CATALOG_PATH):
        return None
    try:
        with open(CATALOG_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        print(f"Warning: cannot read the model catalog cache ({type(e).__name__})")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
        return None
    return data


def _save_cache_file(catalog: Dict[str, Any]):
    Path(os.path.dirname(CATALOG_PATH) or ".").mkdir(parents=True, exist_ok=True)
    _write_json(CATALOG_PATH, catalog)


async def fetch_catalog(transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """Download the OpenRouter catalog (raises on any failure)."""
    if transport is None:
        transport = _transport
    async with httpx.AsyncClient(timeout=CATALOG_TIMEOUT, transport=transport) as client:
        response = await client.get(CATALOG_URL)
        response.raise_for_status()
        models = parse_catalog(response.json())
    if not models:
        raise ValueError("empty catalog")
    return {"fetched_at": datetime.now(timezone.utc).isoformat(), "models": models}


async def ensure_catalog(transport: Optional[httpx.AsyncBaseTransport] = None) -> Optional[Dict[str, Any]]:
    """
    The catalog, refreshed when missing or older than 24 h.

    Never raises: on failure the old catalog (or None) is kept, and no new
    attempt is made for CATALOG_RETRY_AFTER seconds.
    """
    global _catalog, _last_failure
    if _catalog is None:
        _catalog = await asyncio.to_thread(_load_cache_file)
    if _catalog is not None and _age_seconds(_catalog.get("fetched_at")) < CATALOG_MAX_AGE:
        return _catalog
    if _last_failure is not None and time.monotonic() - _last_failure < CATALOG_RETRY_AFTER:
        return _catalog
    try:
        catalog = await asyncio.wait_for(fetch_catalog(transport), CATALOG_TIMEOUT)
    except Exception as e:
        _last_failure = time.monotonic()
        print(f"Model catalog fetch failed: {safe_error_message(e)}")
        return _catalog
    _catalog = catalog
    _last_failure = None
    try:
        await asyncio.to_thread(_save_cache_file, catalog)
    except Exception as e:
        print(f"Warning: cannot save the model catalog cache ({type(e).__name__})")
    return _catalog


def _retrieve_result(task: asyncio.Task):
    """Done callback: never leave a prefetch exception unretrieved."""
    if not task.cancelled() and task.exception() is not None:
        print(f"Model catalog prefetch failed: {type(task.exception()).__name__}")


def prefetch_catalog() -> asyncio.Task:
    """
    Background ensure_catalog() shared by concurrent runs (one fetch at a time).

    The module keeps a strong reference until the task is replaced, so it is
    never garbage collected mid-fetch; its result is always retrieved.
    """
    global _prefetch
    loop = asyncio.get_running_loop()
    if _prefetch is None or _prefetch.done() or _prefetch.get_loop() is not loop:
        _prefetch = loop.create_task(ensure_catalog())
        _prefetch.add_done_callback(_retrieve_result)
    return _prefetch


async def wait_for_catalog(task: asyncio.Task, timeout: float) -> bool:
    """
    Wait at most `timeout` seconds for a prefetch; a timeout leaves it running.

    Returns:
        True if the prefetch finished in time
    """
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout)
        return True
    except asyncio.TimeoutError:
        print("Model catalog not ready; costs stay unknown where not priced")
        return False
    except Exception as e:
        print(f"Model catalog prefetch failed: {type(e).__name__}")
        return False


def catalog_models() -> Optional[Dict[str, Dict[str, Any]]]:
    """Models of the catalog in memory (no I/O), or None if not loaded."""
    if _catalog is None:
        return None
    models = _catalog.get("models")
    return models if isinstance(models, dict) else None


def catalog_price(openrouter_id: str) -> Optional[Tuple[float, float]]:
    """(input, output) USD per token from the catalog in memory (no I/O), or None."""
    if _catalog is None:
        return None
    entry = (_catalog.get("models") or {}).get(openrouter_id)
    if not isinstance(entry, dict):
        return None
    prompt, completion = _to_price(entry.get("prompt")), _to_price(entry.get("completion"))
    if prompt is None or completion is None:
        return None
    return prompt, completion


# --- pricing ---

def price_call(
    provider: str,
    model: str,
    openrouter_id: str,
    input_tokens: Optional[int],
    output_tokens: Optional[int],
    reported_cost: Optional[float] = None
) -> Tuple[Optional[float], str]:
    """
    Cost of one call in USD and its source.

    Priority: 1) cost reported by the API ("provider"); 2) tokens x the
    data/models.json price, direct mode only ("estimated"); 3) tokens x the
    OpenRouter catalog price of the OpenRouter id ("estimated"); otherwise
    (None, "unknown"). Never rounded.

    Args:
        provider: Provider actually called ("openrouter" or a vendor)
        model: Model id actually sent
        openrouter_id: The member's OpenRouter model id
    """
    if reported_cost is not None:
        return float(reported_cost), PROVIDER
    if input_tokens is None or output_tokens is None:
        return None, UNKNOWN
    if provider != "openrouter":
        prices = direct_models.direct_price(provider, model)
        if prices is not None:
            return cost_per_mtok(input_tokens, output_tokens, *prices), ESTIMATED
    prices = catalog_price(openrouter_id)
    if prices is not None:
        return cost_per_token(input_tokens, output_tokens, *prices), ESTIMATED
    return None, UNKNOWN


def usage_record(
    member_id: str,
    stage: Stage,
    provider: str,
    model: str,
    openrouter_id: str,
    usage: Optional[Usage]
) -> Dict[str, Any]:
    """
    Usage record of one call (spec format plus provider).

    usage None (cancelled call, error, or an API without usage) gives null
    tokens and, unless priced otherwise, cost_source "unknown".
    """
    input_tokens = usage.input_tokens if usage is not None else None
    output_tokens = usage.output_tokens if usage is not None else None
    reported = usage.cost if usage is not None else None
    cost, source = price_call(provider, model, openrouter_id, input_tokens, output_tokens, reported)
    return {
        "member_id": member_id,
        "stage": stage,
        "provider": provider,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost,
        "cost_source": source,
    }


def needs_estimate(record: Dict[str, Any]) -> bool:
    """True if a record has tokens but no cost yet."""
    return (
        record.get("cost_usd") is None
        and record.get("input_tokens") is not None
        and record.get("output_tokens") is not None
    )


def reprice(record: Dict[str, Any], openrouter_id: str) -> Dict[str, Any]:
    """Record with a cost estimated from current prices, if it had none."""
    if not needs_estimate(record):
        return record
    cost, source = price_call(
        record["provider"], record["model"], openrouter_id,
        record["input_tokens"], record["output_tokens"],
    )
    return {**record, "cost_usd": cost, "cost_source": source}
