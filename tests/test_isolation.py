"""The shared fixture keeps tests off the real data/ directory and the network."""

import asyncio
import os

import httpx
import pytest

from backend import config, direct_models, pricing, settings, storage


def test_data_paths_are_in_tmp_path(tmp_path):
    root = str(tmp_path)
    for path in (
        storage.DATA_DIR, config.DATA_DIR, settings.SETTINGS_PATH, direct_models.MODELS_PATH,
        pricing.CATALOG_PATH, config.SETTINGS_PATH, config.MODELS_PATH, config.OPENROUTER_CATALOG_PATH,
    ):
        assert os.path.abspath(path).startswith(root)


def test_conversations_are_written_to_tmp_path(tmp_path):
    storage.create_conversation("isolation-check")
    assert os.path.exists(tmp_path / "conversations" / "isolation-check.json")


def test_real_async_transport_is_blocked():
    async def go():
        async with httpx.AsyncClient() as client:
            await client.get("http://127.0.0.1:9/")

    with pytest.raises(RuntimeError, match="network blocked in tests"):
        asyncio.run(go())


def test_real_sync_transport_is_blocked():
    with httpx.Client() as client:
        with pytest.raises(RuntimeError, match="network blocked in tests"):
            client.get("http://127.0.0.1:9/")


def test_mock_transport_still_works():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))

    async def go():
        async with httpx.AsyncClient(transport=transport) as client:
            return (await client.get("http://test/")).json()

    assert asyncio.run(go()) == {"ok": True}
