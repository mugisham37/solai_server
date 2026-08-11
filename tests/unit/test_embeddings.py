"""Unit tests for the Gemini embedding client — HTTP mocked, no real calls."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai.providers.embeddings import GeminiEmbedder
from app.core.settings import Settings


def _settings(**overrides) -> Settings:
    defaults = {
        "app_secret_key": "dev-secret-key-please-change-1234567890",
        "gemini_api_key": "test-gemini-key",
    }
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.mark.asyncio
async def test_embed_success() -> None:
    resp = MagicMock()
    resp.json.return_value = {"embedding": {"values": [0.1, 0.2, 0.3]}}
    resp.raise_for_status = MagicMock()
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=resp)):
        embedder = GeminiEmbedder(_settings())
        result = await embedder.embed("a beaded bracelet")
    assert result == [0.1, 0.2, 0.3]


@pytest.mark.asyncio
async def test_embed_no_api_key_returns_none() -> None:
    embedder = GeminiEmbedder(_settings(gemini_api_key=""))
    assert await embedder.embed("anything") is None


@pytest.mark.asyncio
async def test_embed_empty_text_returns_none() -> None:
    embedder = GeminiEmbedder(_settings())
    assert await embedder.embed("   ") is None


@pytest.mark.asyncio
async def test_embed_http_failure_returns_none_not_raise() -> None:
    with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=RuntimeError("network down"))):
        embedder = GeminiEmbedder(_settings())
        result = await embedder.embed("a beaded bracelet")
    assert result is None
