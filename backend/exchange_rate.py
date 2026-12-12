"""USD/PLN rate from the NBP public API (table A), saved in data/settings.json."""

import asyncio
from datetime import date, datetime, timezone
from typing import Any, Dict, Optional

import httpx

from . import settings
from .providers.base import safe_error_message

NBP_URL = "https://api.nbp.pl/api/exchangerates/rates/a/usd/?format=json"
NBP_TIMEOUT = 5.0
SETTINGS_KEY = "exchange_rate"

# Tests set a mock transport here; None = real network
_transport: Optional[httpx.AsyncBaseTransport] = None

# Last known rate {rate, effective_date, fetched_at} (None = not loaded yet)
_current: Optional[Dict[str, Any]] = None
# True once a fetch succeeded in this process and no later fetch failed
_fresh = False


def _short_error(error: BaseException) -> str:
    message = safe_error_message(error)
    if message == "Invalid response from provider":
        return "Invalid response from NBP"
    return message


def _saved_rate() -> Dict[str, Any]:
    """Rate saved in settings.json, or {} if none or malformed."""
    saved = settings.load_settings().get(SETTINGS_KEY)
    if not isinstance(saved, dict):
        return {}
    rate = saved.get("rate")
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate <= 0:
        return {}
    return saved


def _response(current: Dict[str, Any], stale: bool, error: Optional[str] = None) -> Dict[str, Any]:
    result = {
        "base": "USD",
        "quote": "PLN",
        "rate": current.get("rate"),
        "effective_date": current.get("effective_date"),
        "fetched_at": current.get("fetched_at"),
        "stale": stale,
        "source": "NBP",
    }
    if error is not None:
        result["error"] = error
    return result


async def fetch_nbp_rate(transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """Download the current mid rate (raises on any failure)."""
    if transport is None:
        transport = _transport
    async with httpx.AsyncClient(timeout=NBP_TIMEOUT, transport=transport) as client:
        response = await client.get(NBP_URL, headers={"Accept": "application/json"})
        response.raise_for_status()
        entry = response.json()["rates"][0]
    rate = entry["mid"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate <= 0:
        raise ValueError("invalid rate")
    effective_date = date.fromisoformat(entry["effectiveDate"]).isoformat()
    return {
        "rate": float(rate),
        "effective_date": effective_date,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


async def get_rate() -> Dict[str, Any]:
    """Last known rate; stale until a fetch succeeds in this process."""
    global _current
    if _current is None:
        _current = await asyncio.to_thread(_saved_rate)
    return _response(_current, stale=not _fresh or _current.get("rate") is None)


async def refresh_rate(transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """
    Fetch a new rate and save it. On failure the last saved rate is returned
    with stale true and a short error (never raises).
    """
    global _current, _fresh
    try:
        fetched = await asyncio.wait_for(fetch_nbp_rate(transport), NBP_TIMEOUT + 1)
    except Exception as e:
        error = _short_error(e)
        print(f"Exchange rate fetch failed: {error}")
        _fresh = False
        if _current is None:
            _current = await asyncio.to_thread(_saved_rate)
        return _response(_current, stale=True, error=error)

    _current = fetched
    _fresh = True
    try:
        await asyncio.to_thread(settings.update_settings, {SETTINGS_KEY: fetched})
    except Exception as e:
        print(f"Warning: cannot save the exchange rate ({type(e).__name__})")
    return _response(fetched, stale=False)
