"""Configuration for the LLM Council."""

import os
from dotenv import load_dotenv

load_dotenv()

# OpenRouter API key
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")

# Council members - list of OpenRouter model identifiers
COUNCIL_MODELS = [
    "openai/gpt-6.2-sol",
    "anthropic/claude-opus-5.5",
    "google/gemini-4-neon",
    "x-ai/grok-4.7",
    "deepseek/deepseek-v4.1-flash-1017",
    "z-ai/glm-5.4",
    "moonshotai/kimi-k3.1-pro",
]

# Chairman model - synthesizes final response
CHAIRMAN_MODEL = "anthropic/claude-opus-5.5"

# OpenRouter API endpoint
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"

# Data directory for conversation storage
DATA_DIR = "data/conversations"
