"""Direct-mode models from data/models.json: provider ids and manual prices."""

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .config import MODELS_PATH, MODELS_SEED_PATH
from .storage import _write_json

_lock = threading.RLock()

# Parsed file and the (path, mtime_ns, size) it came from; re-read when the user edits it.
# Size is in the key so two quick writes with the same coarse mtime still differ.
_cache: Optional[Dict[str, Any]] = None
_cache_key: Optional[Tuple[str, int, int]] = None


def _read_json(path: str) -> Dict[str, Any]:
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError("models file must be an object with a models list")
    return data


def ensure_models_file():
    """Copy the committed seed to data/models.json if it does not exist yet."""
    with _lock:
        if os.path.exists(MODELS_PATH):
            return
        Path(os.path.dirname(MODELS_PATH) or ".").mkdir(parents=True, exist_ok=True)
        _write_json(MODELS_PATH, _read_json(MODELS_SEED_PATH))


def load_models() -> Dict[str, Any]:
    """
    Contents of data/models.json ({prices_updated, models[]}).

    Falls back to the committed seed when the file is missing or invalid,
    so model ids keep working before the first startup copy.
    """
    global _cache, _cache_key
    with _lock:
        path = MODELS_PATH
        try:
            stat = os.stat(path)
            key = (path, stat.st_mtime_ns, stat.st_size)
        except OSError:
            key = (MODELS_SEED_PATH, -1, -1)
            path = MODELS_SEED_PATH
        if _cache is not None and _cache_key == key:
            return _cache
        try:
            data = _read_json(path)
        except Exception as e:
            print(f"Warning: {path} is invalid ({type(e).__name__}); using the seed")
            data = _read_json(MODELS_SEED_PATH)
        _cache, _cache_key = data, key
        return data


def find_by_openrouter_id(openrouter_id: str) -> Optional[Dict[str, Any]]:
    """The models.json entry for an OpenRouter id, or None."""
    for entry in load_models()["models"]:
        if isinstance(entry, dict) and entry.get("openrouter_id") == openrouter_id:
            return entry
    return None


def direct_model_id(openrouter_id: str) -> str:
    """Model id for the provider's own API; the part after "/" if not listed."""
    entry = find_by_openrouter_id(openrouter_id)
    if entry is not None and isinstance(entry.get("id"), str) and entry["id"]:
        return entry["id"]
    return openrouter_id.split("/", 1)[-1]


def _price(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def direct_price(provider: str, model_id: str) -> Optional[Tuple[float, float]]:
    """
    Manual price of a direct-mode model in USD per million tokens.

    Returns:
        (input, output) or None when the model is not listed or a price is unset
    """
    for entry in load_models()["models"]:
        if not isinstance(entry, dict):
            continue
        if entry.get("provider") == provider and entry.get("id") == model_id:
            price_in = _price(entry.get("input_usd_per_mtok"))
            price_out = _price(entry.get("output_usd_per_mtok"))
            if price_in is None or price_out is None:
                return None
            return price_in, price_out
    return None
