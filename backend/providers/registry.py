"""Choose an adapter for a council member based on key_mode."""

from typing import Any, Dict, List, Optional, Tuple

from .. import config, settings
from .anthropic import AnthropicProvider
from .base import Provider
from .openai_compat import OpenAICompatProvider


def _openai_compat(provider: str, api_key: str) -> OpenAICompatProvider:
    info = config.PROVIDERS[provider]
    return OpenAICompatProvider(
        info["base_url"], api_key, send_include_usage=info["send_include_usage"]
    )


def call_target(member: Dict[str, Any], key_mode: Optional[str] = None) -> Tuple[str, str]:
    """
    Provider that a call for this member goes to and the model id it sends.

    Returns:
        ("openrouter", OpenRouter id) in openrouter mode, otherwise
        (member's provider, direct model id)
    """
    if key_mode is None:
        key_mode = settings.get_key_mode()
    if key_mode == "openrouter":
        return "openrouter", member["model"]
    return member.get("provider") or "", config.direct_model_id(member["model"])


def get_provider(
    member: Dict[str, Any],
    key_mode: Optional[str] = None,
) -> Tuple[Optional[Provider], str, Optional[str]]:
    """
    Pick the adapter and model id for a member (or the chairman).

    Modes:
    - "openrouter": every model goes through OpenRouter with its OpenRouter id
    - "direct": the member's own provider with its key; there is no fallback
      to OpenRouter even if that key is set (no mixed mode)

    Args:
        member: Dict with "provider" (vendor) and "model" (OpenRouter id)
        key_mode: "openrouter" or "direct" (defaults to the settings key mode;
            a run passes its own snapshot)

    Returns:
        Tuple of (provider or None, model id, short error or None).
        When the error is set no call must be made.
    """
    if key_mode is None:
        key_mode = settings.get_key_mode()
    model = member["model"]

    if key_mode == "openrouter":
        api_key = config.get_api_key("openrouter")
        if not api_key:
            return None, model, "No API key for openrouter"
        return _openai_compat("openrouter", api_key), model, None

    if key_mode != "direct":
        return None, model, "Unknown key mode"

    provider = member.get("provider")
    direct_model = config.direct_model_id(model)
    if provider not in config.PROVIDERS or provider == "openrouter":
        return None, direct_model, f"Unknown provider {provider}"

    api_key = config.get_api_key(provider)
    if not api_key:
        return None, direct_model, f"No API key for {provider}"

    if provider == "anthropic":
        return AnthropicProvider(api_key), direct_model, None
    return _openai_compat(provider, api_key), direct_model, None


def providers_status() -> Dict[str, Any]:
    """Key mode and, per provider, whether a key is set (never the key itself)."""
    providers: List[Dict[str, Any]] = [
        {"provider": name, "key_set": config.get_api_key(name) is not None}
        for name in config.PROVIDERS
    ]
    return {"key_mode": settings.get_key_mode(), "providers": providers}
