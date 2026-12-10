"""Configuration for the LLM Council."""

import os
from typing import List, Dict, Any
from dotenv import load_dotenv

load_dotenv()

# OpenRouter API key
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")


def default_label(model: str) -> str:
    """Default display label for a model: the part after the last "/"."""
    return model.split("/")[-1]


def make_member_labels(models: List[str]) -> List[str]:
    """
    Build display labels for a list of models, keeping them unique.

    The first occurrence of a label stays bare; later members that would get
    the same label receive " #2", " #3", ... suffixes.

    Args:
        models: Model identifiers in council order (duplicates allowed)

    Returns:
        List of labels aligned with the input
    """
    labels = []
    used = set()
    counts: Dict[str, int] = {}
    for model in models:
        base = default_label(model)
        counts[base] = counts.get(base, 0) + 1
        label = base if counts[base] == 1 else f"{base} #{counts[base]}"
        # Guard against a suffixed label colliding with a real one
        while label in used:
            counts[base] += 1
            label = f"{base} #{counts[base]}"
        used.add(label)
        labels.append(label)
    return labels


def build_members(models: List[str], provider: str = "openrouter") -> List[Dict[str, Any]]:
    """
    Build council members (ids m1..mN) from model identifiers.

    Args:
        models: Model identifiers in council order (duplicates allowed)
        provider: Provider name for every member

    Returns:
        List of member dicts {id, provider, model, label}
    """
    labels = make_member_labels(models)
    return [
        {"id": f"m{i}", "provider": provider, "model": model, "label": label}
        for i, (model, label) in enumerate(zip(models, labels), start=1)
    ]


# Council members - each has its own id, so the same model may appear twice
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
    "provider": "openrouter",
    "model": "anthropic/claude-opus-5.5",
    "label": default_label("anthropic/claude-opus-5.5"),
}

# Model used for conversation title generation (fast and cheap)
TITLE_MODEL = "deepseek/deepseek-v4.1-flash-1017"

# OpenRouter API endpoint
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"

# Data directory for conversation storage
DATA_DIR = "data/conversations"
