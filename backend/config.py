"""Configuration for the LLM Council."""

import os
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

load_dotenv()

# Key mode: "openrouter" (one key for every model) or "direct" (one key per
# provider, no mixing). KEY_MODE from the environment is only the first-run
# default; data/settings.json is the source of truth (settings.get_key_mode).
KEY_MODES = ("openrouter", "direct")
KEY_MODE = os.getenv("KEY_MODE", "openrouter").strip().lower()
if KEY_MODE not in KEY_MODES:
    print("Warning: KEY_MODE is invalid (expected openrouter or direct); using openrouter")
    KEY_MODE = "openrouter"

# Providers: env var holding the API key, OpenAI-compatible base URL and
# whether to send stream_options.include_usage (needed for usage in a stream).
# - openrouter always sends usage; include_usage is deprecated there
# - zai: support for stream_options is unverified, so it is not sent
# - anthropic uses its native Messages API (no OpenAI-compatible base URL)
# Keys are read from the environment only and stay in backend memory.
PROVIDERS: Dict[str, Dict[str, Any]] = {
    "openrouter": {"env": "OPENROUTER_API_KEY", "base_url": "https://openrouter.ai/api/v1", "send_include_usage": False},
    "openai": {"env": "OPENAI_API_KEY", "base_url": "https://api.openai.com/v1", "send_include_usage": True},
    "anthropic": {"env": "ANTHROPIC_API_KEY", "base_url": None, "send_include_usage": False},
    "google": {"env": "GOOGLE_API_KEY", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "send_include_usage": True},
    "xai": {"env": "XAI_API_KEY", "base_url": "https://api.x.ai/v1", "send_include_usage": True},
    "deepseek": {"env": "DEEPSEEK_API_KEY", "base_url": "https://api.deepseek.com", "send_include_usage": True},
    "zai": {"env": "ZAI_API_KEY", "base_url": "https://api.z.ai/api/paas/v4", "send_include_usage": False},
    "moonshot": {"env": "MOONSHOT_API_KEY", "base_url": "https://api.moonshot.ai/v1", "send_include_usage": True},
}


def get_api_key(provider: str) -> Optional[str]:
    """API key for a provider from the environment, or None if unset or empty."""
    info = PROVIDERS.get(provider)
    if info is None:
        return None
    value = (os.getenv(info["env"]) or "").strip()
    return value or None


# OpenRouter id prefix -> provider (vendor) used in direct mode
OPENROUTER_PREFIX_TO_PROVIDER = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google",
    "x-ai": "xai",
    "deepseek": "deepseek",
    "z-ai": "zai",
    "moonshotai": "moonshot",
}


def provider_for_model(model: str) -> str:
    """Provider (vendor) for an OpenRouter model id, e.g. "x-ai/grok-4.7" -> "xai"."""
    prefix = model.split("/", 1)[0]
    return OPENROUTER_PREFIX_TO_PROVIDER.get(prefix, prefix)


def direct_model_id(openrouter_id: str) -> str:
    """
    Model id for the provider's own API: looked up in data/models.json by
    OpenRouter id, otherwise the part after "/".
    """
    from .direct_models import direct_model_id as lookup
    return lookup(openrouter_id)


# Per-call timeout in seconds; reasoning models may get more (keys: OpenRouter ids)
DEFAULT_TIMEOUT = 120.0
MODEL_TIMEOUTS: Dict[str, float] = {}


def model_timeout(model: str) -> float:
    """Timeout for one call to a model (OpenRouter id)."""
    return MODEL_TIMEOUTS.get(model, DEFAULT_TIMEOUT)


# Anthropic Messages API requires max_tokens; per-model overrides use direct ids
ANTHROPIC_MAX_TOKENS = 8192
ANTHROPIC_MAX_TOKENS_BY_MODEL: Dict[str, int] = {}


def default_label(model: str) -> str:
    """Default display label for a model: the part after the last "/"."""
    return model.split("/")[-1]


def make_member_labels(
    models: List[str],
    persona_names: Optional[List[Optional[str]]] = None
) -> List[str]:
    """
    Build display labels for a list of models, keeping them unique.

    A member with a persona is labelled "<model> - <persona name>". The first
    occurrence of a label stays bare; later members that would get the same
    label receive " #2", " #3", ... suffixes (so the same model with two
    different personas needs none).

    Args:
        models: Model identifiers in council order (duplicates allowed)
        persona_names: Persona name per model (None = no persona)

    Returns:
        List of labels aligned with the input
    """
    if persona_names is None:
        persona_names = [None] * len(models)
    labels = []
    used = set()
    counts: Dict[str, int] = {}
    for model, persona_name in zip(models, persona_names):
        base = default_label(model)
        if persona_name:
            base = f"{base} - {persona_name}"
        counts[base] = counts.get(base, 0) + 1
        label = base if counts[base] == 1 else f"{base} #{counts[base]}"
        # Guard against a suffixed label colliding with a real one
        while label in used:
            counts[base] += 1
            label = f"{base} #{counts[base]}"
        used.add(label)
        labels.append(label)
    return labels


def build_members(models: List[str]) -> List[Dict[str, Any]]:
    """
    Build council members (ids m1..mN) from model identifiers.

    Args:
        models: OpenRouter model identifiers in council order (duplicates allowed)

    Returns:
        List of member dicts {id, provider, model, label}; provider is the
        vendor derived from the OpenRouter prefix
    """
    labels = make_member_labels(models)
    return [
        {"id": f"m{i}", "provider": provider_for_model(model), "model": model, "label": label}
        for i, (model, label) in enumerate(zip(models, labels), start=1)
    ]


# A council needs at least this many members (spec); the UI warns above 6
MIN_MEMBERS = 2


def build_council(
    members: List[Dict[str, Any]],
    chairman: Dict[str, Any],
    personas: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """
    Council snapshot for one message from member and chairman specs.

    The persona's name and system prompt are copied into the snapshot, so a
    saved message shows how it was generated even after the persona changes.

    Args:
        members: Validated specs {provider, model, persona_id} in council order
            (duplicates allowed)
        chairman: Validated spec {provider, model}
        personas: Current personas {id, name, system_prompt}; a persona_id
            not found here is treated as no persona

    Returns:
        {"members": [{id, provider, model, label, persona_id, persona}],
         "chairman": {provider, model, label}}; ids are m1..mN and persona is
        {name, system_prompt} or None
    """
    by_id = {p["id"]: p for p in personas or []}
    found = [by_id.get(m.get("persona_id")) if m.get("persona_id") else None for m in members]
    labels = make_member_labels(
        [m["model"] for m in members], [p["name"] if p else None for p in found]
    )
    return {
        "members": [
            {
                "id": f"m{i}",
                "provider": m["provider"],
                "model": m["model"],
                "label": label,
                "persona_id": m["persona_id"] if persona else None,
                "persona": (
                    {"name": persona["name"], "system_prompt": persona["system_prompt"]}
                    if persona else None
                ),
            }
            for i, (m, label, persona) in enumerate(zip(members, labels, found), start=1)
        ],
        "chairman": {
            "provider": chairman["provider"],
            "model": chairman["model"],
            "label": default_label(chairman["model"]),
        },
    }


# Default council (first-run preset in data/settings.json) - each has its own
# id, so the same model may appear twice
COUNCIL_MEMBERS = build_members([
    "openai/gpt-6.2-sol",
    "anthropic/claude-opus-5.5",
    "google/gemini-4-neon",
    "x-ai/grok-4.7",
    "deepseek/deepseek-v4.1-flash-1017",
    "z-ai/glm-5.4",
    "moonshotai/kimi-k3.1-pro",
])

# Chairman - synthesizes final response (its member_id in results is "chairman")
CHAIRMAN = {
    "provider": "anthropic",
    "model": "anthropic/claude-opus-5.5",
    "label": default_label("anthropic/claude-opus-5.5"),
}

# Model used for conversation title generation (fast and cheap)
TITLE_MODEL = {
    "provider": "deepseek",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "label": default_label("deepseek/deepseek-v4.1-flash-1017"),
}

# Data directory for conversation storage
DATA_DIR = "data/conversations"

# Settings file: key mode, currency, theme, presets, personas, USD/PLN rate
SETTINGS_PATH = "data/settings.json"

# Direct-mode models (ids and prices); copied from the committed seed on startup
MODELS_PATH = "data/models.json"
MODELS_SEED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models.default.json")

# Cache of the public OpenRouter model catalog (prices for estimates)
OPENROUTER_CATALOG_PATH = "data/openrouter_models.json"
