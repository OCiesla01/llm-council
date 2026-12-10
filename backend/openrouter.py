"""OpenRouter API client for making LLM requests."""

import asyncio
import httpx
from typing import List, Dict, Any, Optional, Tuple
from .config import OPENROUTER_API_KEY, OPENROUTER_API_URL


def safe_error_message(error: BaseException) -> str:
    """
    Turn an exception into a short message that is safe to store and show.

    Never includes request headers, URLs or response bodies, so API keys
    cannot leak through it.

    Args:
        error: The exception raised by a model call

    Returns:
        Short message such as "HTTP 429 Too Many Requests" or "Timeout"
    """
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        reason = error.response.reason_phrase or ""
        return f"HTTP {status} {reason}".strip()
    if isinstance(error, httpx.TimeoutException):
        return "Timeout"
    if isinstance(error, httpx.ConnectError):
        return "Connection error"
    if isinstance(error, (KeyError, IndexError, ValueError)):
        return "Invalid response from provider"
    return type(error).__name__


async def query_model_with_error(
    model: str,
    messages: List[Dict[str, str]],
    timeout: float = 120.0
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Query a single model via OpenRouter API, reporting failures.

    Args:
        model: OpenRouter model identifier (e.g., "openai/gpt-4o")
        messages: List of message dicts with 'role' and 'content'
        timeout: Request timeout in seconds

    Returns:
        Tuple of (response dict or None, short safe error message or None)
    """
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": messages,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                OPENROUTER_API_URL,
                headers=headers,
                json=payload
            )
            response.raise_for_status()

            data = response.json()
            message = data['choices'][0]['message']

            return {
                'content': message.get('content'),
                'reasoning_details': message.get('reasoning_details')
            }, None

    except Exception as e:
        error = safe_error_message(e)
        print(f"Error querying model {model}: {error}")
        return None, error


async def query_model(
    model: str,
    messages: List[Dict[str, str]],
    timeout: float = 120.0
) -> Optional[Dict[str, Any]]:
    """
    Query a single model via OpenRouter API.

    Returns:
        Response dict with 'content' and optional 'reasoning_details', or None if failed
    """
    response, _error = await query_model_with_error(model, messages, timeout)
    return response


async def query_models_parallel(
    models: List[str],
    messages: List[Dict[str, str]]
) -> List[Tuple[Optional[Dict[str, Any]], Optional[str]]]:
    """
    Query multiple models in parallel.

    Every entry is an independent call, so the same model may appear more
    than once. A failure in one call never affects the others.

    Args:
        models: List of OpenRouter model identifiers (duplicates allowed)
        messages: List of message dicts to send to each model

    Returns:
        List aligned with `models` of (response dict or None, error or None)
    """
    # Create tasks for all models
    tasks = [query_model_with_error(model, messages) for model in models]

    # Wait for all to complete
    results = await asyncio.gather(*tasks, return_exceptions=True)

    # Keep results by position; turn unexpected exceptions into safe errors
    return [
        (None, safe_error_message(r)) if isinstance(r, BaseException) else r
        for r in results
    ]
