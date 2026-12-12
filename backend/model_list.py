"""GET /api/models: models available in the current key mode, with prices."""

import asyncio
from typing import Any, Dict, List, Optional

from . import config, direct_models, pricing, settings

NO_KEY = "no_key"
NO_OPENROUTER_KEY = "no_openrouter_key"


def _per_mtok(per_token: Any) -> Optional[float]:
    """USD per token -> USD per million tokens (rounded against float noise)."""
    if isinstance(per_token, bool) or not isinstance(per_token, (int, float)):
        return None
    return round(per_token * 1_000_000, 6)


def _direct_entries() -> List[Dict[str, Any]]:
    """Valid entries of data/models.json."""
    return [
        e for e in direct_models.load_models()["models"]
        if isinstance(e, dict) and isinstance(e.get("provider"), str) and e["provider"]
        and isinstance(e.get("id"), str) and e["id"]
    ]


def _direct_id(openrouter_id: str) -> Optional[str]:
    entry = direct_models.find_by_openrouter_id(openrouter_id)
    if entry is not None and isinstance(entry.get("id"), str) and entry["id"]:
        return entry["id"]
    return None


def _model(
    model_id: str,
    name: Optional[str],
    provider: str,
    direct_id: Optional[str],
    price_in: Optional[float],
    price_out: Optional[float],
    available: bool,
    reason: Optional[str],
) -> Dict[str, Any]:
    return {
        "id": model_id,
        "name": name or model_id,
        "provider": provider,
        "direct_id": direct_id,
        "input_usd_per_mtok": price_in,
        "output_usd_per_mtok": price_out,
        "available": available,
        "reason": None if available else reason,
    }


def direct_mode_models() -> List[Dict[str, Any]]:
    """data/models.json entries; available iff the vendor's key is set."""
    models = []
    for entry in _direct_entries():
        provider = entry["provider"]
        # Entries without an OpenRouter id get "<provider>/<id>", which
        # direct_model_id maps back to the id
        model_id = entry.get("openrouter_id") or f"{provider}/{entry['id']}"
        usable = provider in config.PROVIDERS and provider != "openrouter"
        available = usable and config.get_api_key(provider) is not None
        models.append(_model(
            model_id, entry.get("name"), provider, entry["id"],
            direct_models._price(entry.get("input_usd_per_mtok")),
            direct_models._price(entry.get("output_usd_per_mtok")),
            available, NO_KEY,
        ))
    return models


def _openrouter_fallback(available: bool) -> List[Dict[str, Any]]:
    """Catalog unavailable: models.json and preset models, prices unknown."""
    models: Dict[str, Dict[str, Any]] = {}
    for entry in _direct_entries():
        model_id = entry.get("openrouter_id")
        if isinstance(model_id, str) and model_id and model_id not in models:
            models[model_id] = _model(
                model_id, entry.get("name"), entry["provider"], entry["id"],
                None, None, available, NO_OPENROUTER_KEY,
            )
    for preset in settings.get_settings()["presets"]:
        for spec in [*preset["members"], preset["chairman"]]:
            model_id = spec["model"]
            if model_id not in models:
                models[model_id] = _model(
                    model_id, config.default_label(model_id), spec["provider"],
                    _direct_id(model_id), None, None, available, NO_OPENROUTER_KEY,
                )
    return list(models.values())


async def openrouter_mode_models() -> List[Dict[str, Any]]:
    """The OpenRouter catalog; available iff the OpenRouter key is set."""
    available = config.get_api_key("openrouter") is not None
    await pricing.ensure_catalog()
    catalog = pricing.catalog_models()
    if not catalog:
        return await asyncio.to_thread(_openrouter_fallback, available)
    # One read of models.json for the whole catalog
    listed = await asyncio.to_thread(_direct_entries)
    by_openrouter_id: Dict[str, Dict[str, Any]] = {}
    for e in listed:
        by_openrouter_id.setdefault(e.get("openrouter_id"), e)
    models = []
    for model_id, entry in catalog.items():
        if not isinstance(entry, dict):
            continue
        direct = by_openrouter_id.get(model_id) or {}
        name = entry.get("name") or direct.get("name")
        models.append(_model(
            model_id, name, config.provider_for_model(model_id), direct.get("id"),
            _per_mtok(entry.get("prompt")), _per_mtok(entry.get("completion")),
            available, NO_OPENROUTER_KEY,
        ))
    # Base ids first; variants such as ":free" after them
    models.sort(key=lambda m: (":" in m["id"], m["id"]))
    return models


async def list_models() -> Dict[str, Any]:
    """{"key_mode", "models": [...]} for the current key mode."""
    key_mode = await asyncio.to_thread(settings.get_key_mode)
    if key_mode == "direct":
        models = await asyncio.to_thread(direct_mode_models)
    else:
        models = await openrouter_mode_models()
    return {"key_mode": key_mode, "models": models}
