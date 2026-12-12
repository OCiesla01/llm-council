"""data/settings.json: small app settings (stage 4: the USD/PLN rate)."""

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

from .config import SETTINGS_PATH
from .storage import _write_json

# Every read-modify-write holds this lock (writes come from worker threads)
_lock = threading.RLock()


def _read() -> Dict[str, Any]:
    """Raw file contents; {} if missing. Raises if the file is not a JSON object."""
    if not os.path.exists(SETTINGS_PATH):
        return {}
    with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("settings file must be a JSON object")
    return data


def load_settings() -> Dict[str, Any]:
    """Settings dict; {} when the file is missing or unreadable."""
    with _lock:
        try:
            return _read()
        except Exception as e:
            print(f"Warning: cannot read settings ({type(e).__name__})")
            return {}


def update_settings(changes: Dict[str, Any]) -> Dict[str, Any]:
    """
    Set top-level keys and save atomically; unknown keys are kept.

    An unreadable file is never overwritten (the error propagates).

    Returns:
        The saved settings
    """
    with _lock:
        data = _read()
        data.update(changes)
        Path(os.path.dirname(SETTINGS_PATH) or ".").mkdir(parents=True, exist_ok=True)
        _write_json(SETTINGS_PATH, data)
        return data
