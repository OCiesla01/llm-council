"""POST /api/providers/check: a free request per provider to test its key."""

import asyncio
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .. import config
from .anthropic import ANTHROPIC_VERSION
from .base import safe_error_message

CHECK_TIMEOUT = 10.0

# Tests set a mock transport here; None = real network
_transport: Optional[httpx.AsyncBaseTransport] = None

ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models"

# List-models path under each OpenAI-compatible base URL (free GET, needs the key).
# Checked by the user's live check in stage 5:
# - openrouter: /key (key info; /models is public and would not test the key)
# - zai: /models under the paas/v4 base
# The others (openai, google, xai, deepseek, moonshot) document GET {base}/models.
CHECK_PATHS = {
    "openrouter": "/key",
    "openai": "/models",
    "google": "/models",
    "xai": "/models",
    "deepseek": "/models",
    "zai": "/models",
    "moonshot": "/models",
}


def _request(provider: str, api_key: str) -> Tuple[str, Dict[str, str]]:
    """URL and headers of the check request."""
    if provider == "anthropic":
        return ANTHROPIC_MODELS_URL, {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
    base = config.PROVIDERS[provider]["base_url"].rstrip("/")
    return base + CHECK_PATHS.get(provider, "/models"), {"Authorization": f"Bearer {api_key}"}


async def _check_one(
    client: httpx.AsyncClient, provider: str, api_key: str
) -> Tuple[bool, str]:
    url, headers = _request(provider, api_key)
    response = await client.get(url, headers=headers)
    response.raise_for_status()
    return True, "OK"


async def check_provider(provider: str, client: httpx.AsyncClient) -> Dict[str, Any]:
    """Result for one provider; never raises, never contains the key."""
    api_key = config.get_api_key(provider)
    if api_key is None:
        return {"provider": provider, "key_set": False, "ok": None, "message": "no key"}
    try:
        ok, message = await asyncio.wait_for(_check_one(client, provider, api_key), CHECK_TIMEOUT)
    except Exception as e:
        # Status code and reason only: no URL, headers or body
        ok, message = False, safe_error_message(e)
    return {"provider": provider, "key_set": True, "ok": ok, "message": message}


async def check_providers(transport: Optional[httpx.AsyncBaseTransport] = None) -> Dict[str, Any]:
    """Check every provider in parallel (only when the user asks)."""
    if transport is None:
        transport = _transport
    async with httpx.AsyncClient(timeout=CHECK_TIMEOUT, transport=transport) as client:
        results: List[Dict[str, Any]] = await asyncio.gather(
            *(check_provider(name, client) for name in config.PROVIDERS)
        )
    return {"results": results}
