"""data/settings.json: key mode, currency, theme, presets, personas, answer length and the USD/PLN rate."""

import copy
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .config import SETTINGS_PATH
from .storage import _write_json

# Every read-modify-write holds this lock (writes come from worker threads)
_lock = threading.RLock()

# Raw file contents and the (path, mtime_ns, size) they came from; re-read
# when the file changes (e.g. edited by hand)
_cache: Optional[Dict[str, Any]] = None
_cache_key: Optional[Tuple[str, int, int]] = None

CURRENCIES = ("USD", "PLN")
THEMES = ("light", "dark", None)
# Stage 1 conciseness instruction: "off" sends none (see council.stage1_system_prompt)
ANSWER_LENGTHS = ("off", "normal", "tight")

# Persona limits (spec stage 6)
PERSONA_ID_RE = re.compile(r"[a-z0-9_-]{1,40}")
PERSONA_NAME_MAX = 40
PERSONA_PROMPT_MAX = 4000
MAX_PERSONAS = 30

# Keys PUT /api/settings may change (exchange_rate and personas_seeded are read-only)
WRITABLE_KEYS = (
    "key_mode", "currency", "theme", "presets", "default_preset_id", "personas", "answer_length"
)


class SettingsError(ValueError):
    """Invalid settings or council; the message is short and safe to show."""


class SettingsFileError(Exception):
    """settings.json cannot be read; the message is short and safe to show."""


# Invalid-key warnings already printed for one file version (_cache_key)
_warned_key: Optional[Tuple[str, int, int]] = None
_warned: set = set()


def _warn_once(setting_key: str):
    """Print the invalid-key warning once per file mtime/size."""
    global _warned_key, _warned
    if _warned_key != _cache_key:
        _warned_key, _warned = _cache_key, set()
    if setting_key in _warned:
        return
    _warned.add(setting_key)
    print(f"Warning: invalid {setting_key} in settings; using the default")


# --- defaults ---

def default_preset() -> Dict[str, Any]:
    """First-run preset: the council and chairman from config.py."""
    return {
        "id": "p1",
        "name": "Default",
        "members": [
            {"provider": m["provider"], "model": m["model"], "persona_id": None}
            for m in config.COUNCIL_MEMBERS
        ],
        "chairman": {"provider": config.CHAIRMAN["provider"], "model": config.CHAIRMAN["model"]},
    }


def defaults() -> Dict[str, Any]:
    """
    Values for keys missing from the file.

    key_mode comes from the KEY_MODE env var (config.KEY_MODE) only as the
    first-run default; once saved, settings.json is the source of truth.
    """
    return {
        "key_mode": config.KEY_MODE if config.KEY_MODE in config.KEY_MODES else "openrouter",
        "currency": "USD",
        "theme": None,
        "presets": [default_preset()],
        "default_preset_id": "p1",
        "personas": [],
        "answer_length": "normal",
    }


# Starter personas: added once by ensure_settings (personas_seeded), editable
# and deletable; also served by GET /api/personas/defaults
_KEEP_ANSWERING = (
    " Still answer the user's question fully and accurately; this perspective adds to the "
    "answer, it does not replace it. Do not refuse, and do not role-play or announce the role."
)
STARTER_PERSONAS: List[Dict[str, str]] = [
    {
        "id": "skeptic",
        "name": "Skeptic",
        "system_prompt": (
            "Answer from the perspective of a careful skeptic. Look for weak or unstated "
            "assumptions, risks, failure modes and claims that lack evidence, and say what "
            "would need to be true for the answer to hold. Distinguish what is well "
            "established from what is uncertain." + _KEEP_ANSWERING
        ),
    },
    {
        "id": "engineer",
        "name": "Engineer",
        "system_prompt": (
            "Answer from the perspective of a pragmatic engineer. Assess whether the idea is "
            "feasible, what it would take to build or carry out, and what it would cost in "
            "time, money and maintenance. Point out simpler alternatives that achieve most of "
            "the result with less effort." + _KEEP_ANSWERING
        ),
    },
    {
        "id": "marketer",
        "name": "Marketer",
        "system_prompt": (
            "Answer from the perspective of an experienced marketer. Look at the question "
            "through the eyes of the customer: who it is for, what problem it solves for them, "
            "how it is positioned against alternatives, and how it would be explained and sold. "
            "Keep claims honest and grounded." + _KEEP_ANSWERING
        ),
    },
    {
        "id": "user_advocate",
        "name": "User advocate",
        "system_prompt": (
            "Answer from the perspective of an advocate for the end user. Focus on what the "
            "person receiving the result actually needs, and push for simplicity, clarity and "
            "ease of use. Call out complexity, jargon or features that do not serve that "
            "need." + _KEEP_ANSWERING
        ),
    },
]


def starter_personas() -> List[Dict[str, str]]:
    """A copy of the starter personas."""
    return copy.deepcopy(STARTER_PERSONAS)


# --- validation ---

def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SettingsError(f"{what} must be a non-empty string")
    return value.strip()


def validate_member(value: Any, what: str = "member") -> Dict[str, Any]:
    """{provider, model, persona_id} from a council member spec."""
    if not isinstance(value, dict):
        raise SettingsError(f"{what} must be an object")
    persona_id = value.get("persona_id")
    if persona_id is not None and not isinstance(persona_id, str):
        raise SettingsError(f"{what} persona_id must be a string or null")
    return {
        "provider": _text(value.get("provider"), f"{what} provider"),
        "model": _text(value.get("model"), f"{what} model"),
        "persona_id": persona_id or None,
    }


def validate_chairman(value: Any) -> Dict[str, Any]:
    """{provider, model} from a chairman spec; the chairman has no persona."""
    if not isinstance(value, dict):
        raise SettingsError("chairman is required")
    if value.get("persona_id") is not None:
        raise SettingsError("chairman cannot have a persona")
    return {
        "provider": _text(value.get("provider"), "chairman provider"),
        "model": _text(value.get("model"), "chairman model"),
    }


def validate_council(value: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Members and chairman from {"members": [...], "chairman": {...}}.

    Raises:
        SettingsError: fewer than 2 members, missing chairman or bad fields
    """
    if not isinstance(value, dict):
        raise SettingsError("council must be an object")
    members = value.get("members")
    if not isinstance(members, list):
        raise SettingsError("members must be a list")
    if len(members) < config.MIN_MEMBERS:
        raise SettingsError(f"at least {config.MIN_MEMBERS} members are required")
    checked = [validate_member(m) for m in members]
    return checked, validate_chairman(value.get("chairman"))


def validate_presets(value: Any) -> List[Dict[str, Any]]:
    """Normalized presets; ids unique, names non-empty, every council valid."""
    if not isinstance(value, list) or not value:
        raise SettingsError("presets must be a non-empty list")
    presets = []
    seen = set()
    for preset in value:
        if not isinstance(preset, dict):
            raise SettingsError("preset must be an object")
        preset_id = _text(preset.get("id"), "preset id")
        if preset_id in seen:
            raise SettingsError(f"duplicate preset id {preset_id[:40]}")
        seen.add(preset_id)
        name = _text(preset.get("name"), "preset name")
        members, chairman = validate_council(preset)
        presets.append({"id": preset_id, "name": name, "members": members, "chairman": chairman})
    return presets


def validate_persona(value: Any) -> Dict[str, str]:
    """{id, name, system_prompt} from a persona; name and prompt trimmed."""
    if not isinstance(value, dict):
        raise SettingsError("persona must be an object")
    persona_id = value.get("id")
    if not isinstance(persona_id, str) or not PERSONA_ID_RE.fullmatch(persona_id):
        raise SettingsError("persona id must be 1-40 characters: a-z, 0-9, _ or -")
    name = value.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= PERSONA_NAME_MAX:
        raise SettingsError(f"persona name must be 1-{PERSONA_NAME_MAX} characters")
    prompt = value.get("system_prompt")
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= PERSONA_PROMPT_MAX:
        raise SettingsError(f"persona system_prompt must be 1-{PERSONA_PROMPT_MAX} characters")
    return {"id": persona_id, "name": name.strip(), "system_prompt": prompt.strip()}


def validate_personas(value: Any) -> List[Dict[str, str]]:
    """Normalized personas; at most MAX_PERSONAS, ids unique."""
    if not isinstance(value, list):
        raise SettingsError("personas must be a list")
    if len(value) > MAX_PERSONAS:
        raise SettingsError(f"at most {MAX_PERSONAS} personas are allowed")
    personas = []
    seen = set()
    for item in value:
        persona = validate_persona(item)
        if persona["id"] in seen:
            raise SettingsError(f"duplicate persona id {persona['id']}")
        seen.add(persona["id"])
        personas.append(persona)
    return personas


def check_persona_refs(members: List[Dict[str, Any]], personas: List[Dict[str, Any]]):
    """
    Raises:
        SettingsError: a member's persona_id is not one of the personas
    """
    known = {p["id"] for p in personas}
    for member in members:
        persona_id = member.get("persona_id")
        if persona_id is not None and persona_id not in known:
            raise SettingsError(f"unknown persona: {persona_id[:40]}")


def _clear_unknown_persona_refs(
    presets: List[Dict[str, Any]], personas: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Presets with persona_id set to None where it names no persona."""
    known = {p["id"] for p in personas}
    return [
        {**preset, "members": [
            m if m.get("persona_id") in known else {**m, "persona_id": None}
            for m in preset["members"]
        ]}
        for preset in presets
    ]


def _validate_value(key: str, value: Any) -> Any:
    if key == "key_mode":
        if value not in config.KEY_MODES:
            raise SettingsError("key_mode must be openrouter or direct")
        return value
    if key == "currency":
        if value not in CURRENCIES:
            raise SettingsError("currency must be USD or PLN")
        return value
    if key == "theme":
        if value not in THEMES:
            raise SettingsError("theme must be light, dark or null")
        return value
    if key == "presets":
        return validate_presets(value)
    if key == "default_preset_id":
        return _text(value, "default_preset_id")
    if key == "personas":
        return validate_personas(value)
    if key == "answer_length":
        if value not in ANSWER_LENGTHS:
            raise SettingsError("answer_length must be off, normal or tight")
        return value
    raise SettingsError(f"unknown setting {key[:40]}")


def _check_default(full: Dict[str, Any]):
    if full["default_preset_id"] not in {p["id"] for p in full["presets"]}:
        raise SettingsError("default_preset_id must be one of the presets")


# --- file ---

def _read() -> Dict[str, Any]:
    """Raw file contents; {} if missing. Raises if the file is not a JSON object."""
    global _cache, _cache_key
    try:
        stat = os.stat(SETTINGS_PATH)
    except OSError:
        return {}
    key = (SETTINGS_PATH, stat.st_mtime_ns, stat.st_size)
    if _cache is not None and _cache_key == key:
        return copy.deepcopy(_cache)
    with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("settings file must be a JSON object")
    _cache, _cache_key = data, key
    return copy.deepcopy(data)


def _write(data: Dict[str, Any]):
    global _cache, _cache_key
    Path(os.path.dirname(SETTINGS_PATH) or ".").mkdir(parents=True, exist_ok=True)
    _write_json(SETTINGS_PATH, data)
    # Re-read on next access (the new mtime keys the cache)
    _cache, _cache_key = None, None


def load_settings() -> Dict[str, Any]:
    """Raw settings dict; {} when the file is missing or unreadable."""
    with _lock:
        try:
            return _read()
        except Exception as e:
            print(f"Warning: cannot read settings ({type(e).__name__})")
            return {}


def _with_defaults(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Raw settings with missing or invalid known keys replaced by defaults."""
    full = dict(raw)
    fallback = defaults()
    for key in WRITABLE_KEYS:
        if key not in raw:
            full[key] = fallback[key]
            continue
        try:
            full[key] = _validate_value(key, raw[key])
        except SettingsError:
            _warn_once(key)
            full[key] = fallback[key]
    try:
        _check_default(full)
    except SettingsError:
        full["default_preset_id"] = full["presets"][0]["id"]
    # A hand-edited file may name a deleted persona: no persona then
    full["presets"] = _clear_unknown_persona_refs(full["presets"], full["personas"])
    return full


def get_settings() -> Dict[str, Any]:
    """Full settings (defaults filled in); never contains secrets."""
    return _with_defaults(load_settings())


def get_key_mode() -> str:
    """Current key mode ("openrouter" or "direct"); cheap (cached file read)."""
    return get_settings()["key_mode"]


def get_answer_length() -> str:
    """Stage 1 answer length ("off", "normal" or "tight"); cheap (cached file read)."""
    return get_settings()["answer_length"]


def get_personas() -> List[Dict[str, str]]:
    """Current personas; cheap (cached file read)."""
    return get_settings()["personas"]


def default_council() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Members and chairman specs of the default preset."""
    full = get_settings()
    for preset in full["presets"]:
        if preset["id"] == full["default_preset_id"]:
            return copy.deepcopy(preset["members"]), copy.deepcopy(preset["chairman"])
    raise SettingsError("no default preset")


def _seed_personas(raw: Dict[str, Any]) -> bool:
    """
    Add the starter personas whose ids are missing, once (personas_seeded).

    Later deletions are not undone. Invalid stored personas are left alone
    (and not marked seeded). Returns True if raw changed.
    """
    if raw.get("personas_seeded") is True:
        return False
    try:
        personas = validate_personas(raw.get("personas", []))
    except SettingsError:
        _warn_once("personas")
        return False
    known = {p["id"] for p in personas}
    for starter in starter_personas():
        if starter["id"] not in known and len(personas) < MAX_PERSONAS:
            personas.append(starter)
    raw["personas"] = personas
    raw["personas_seeded"] = True
    return True


def ensure_settings() -> Dict[str, Any]:
    """
    Seed missing keys from the defaults and save (startup). Existing values,
    exchange_rate and unknown keys are kept. The starter personas are added
    once (personas_seeded). An unreadable file is never overwritten.
    """
    with _lock:
        raw = _read()
        missing = {k: v for k, v in defaults().items() if k not in raw}
        raw.update(missing)
        seeded = _seed_personas(raw)
        if missing or seeded:
            _write(raw)
            # Re-read so warnings are keyed by the new file version
            raw = _read()
        return _with_defaults(raw)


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
        _write(data)
        return data


def apply_user_settings(changes: Any) -> Dict[str, Any]:
    """
    Validate a partial update from PUT /api/settings and save it.

    Keys other than WRITABLE_KEYS (e.g. exchange_rate) are ignored.

    Raises:
        SettingsError: invalid values (nothing is saved)
        SettingsFileError: settings.json is unreadable (it is not overwritten)

    Returns:
        The full settings after the update
    """
    if not isinstance(changes, dict):
        raise SettingsError("settings must be an object")
    checked = {
        key: _validate_value(key, value)
        for key, value in changes.items() if key in WRITABLE_KEYS
    }
    with _lock:
        try:
            raw = _read()
        except Exception as e:
            raise SettingsFileError(f"Settings file is unreadable ({type(e).__name__})") from None
        full = _with_defaults(raw)
        full.update(checked)
        _check_default(full)
        if "personas" in checked or "presets" in checked:
            # Preset members never name a deleted persona (saved cleaned)
            cleaned = _clear_unknown_persona_refs(full["presets"], full["personas"])
            if cleaned != full["presets"] or "presets" in checked:
                checked["presets"] = cleaned
        if checked:
            update_settings(checked)
        return get_settings()
