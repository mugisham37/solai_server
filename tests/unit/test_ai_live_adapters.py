"""Live AI adapter response-parsing tests — HTTP mocked, no real vendor calls."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai.providers.gemini import GeminiVisionAnalyzer
from app.ai.providers.openai import OpenAIVisionAnalyzer
from app.core.settings import Settings


def _settings(**overrides) -> Settings:
    defaults = {
        "app_secret_key": "dev-secret-key-please-change-1234567890",
        "gemini_api_key": "test-gemini-key",
        "openai_api_key": "test-openai-key",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _fake_response(json_body: dict, *, headers: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.json.return_value = json_body
    resp.headers = headers or {"content-type": "image/webp"}
    resp.content = b"fake-image-bytes"
    resp.raise_for_status = MagicMock()
    return resp


@pytest.mark.asyncio
async def test_gemini_vision_parses_extraction() -> None:
    gemini_payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "item": "beaded bracelet",
                                    "material": "glass beads",
                                    "color": "terracotta",
                                    "category": "Jewellery · handmade",
                                    "condition_guess": "new",
                                    "confidence": 0.91,
                                    "unclear": False,
                                    "issues": [],
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_fake_response({}))), patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=_fake_response(gemini_payload))
    ):
        analyzer = GeminiVisionAnalyzer(_settings())
        result = await analyzer.analyse(image_urls=["https://example.com/photo.webp"], hint=None)

    assert result.item == "beaded bracelet"
    assert result.category == "Jewellery · handmade"
    assert result.confidence == 0.91
    assert result.unclear is False


@pytest.mark.asyncio
async def test_gemini_vision_falls_back_to_general_goods_on_bad_category() -> None:
    gemini_payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "item": "mystery item",
                                    "material": "unknown",
                                    "color": "unknown",
                                    "category": "Not A Real Category",
                                    "condition_guess": "new",
                                    "confidence": 0.5,
                                    "unclear": False,
                                    "issues": [],
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_fake_response({}))), patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=_fake_response(gemini_payload))
    ):
        analyzer = GeminiVisionAnalyzer(_settings())
        result = await analyzer.analyse(image_urls=["https://example.com/photo.webp"], hint=None)

    assert result.category == "General goods"


@pytest.mark.asyncio
async def test_gemini_vision_no_images_short_circuits_without_http_call() -> None:
    with patch("httpx.AsyncClient.post", new=AsyncMock()) as mock_post:
        analyzer = GeminiVisionAnalyzer(_settings())
        result = await analyzer.analyse(image_urls=[], hint=None)

    assert result.unclear is True
    mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_gemini_vision_missing_api_key_raises() -> None:
    analyzer = GeminiVisionAnalyzer(_settings(gemini_api_key=""))
    with pytest.raises(RuntimeError, match="gemini_api_key"):
        await analyzer.analyse(image_urls=["https://example.com/photo.webp"], hint=None)


@pytest.mark.asyncio
async def test_openai_vision_structured_output_parses() -> None:
    openai_payload = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "item": "waist beads",
                            "material": "glass beads",
                            "color": "blue",
                            "category": "Jewellery · handmade",
                            "condition_guess": "new",
                            "confidence": 0.88,
                            "unclear": False,
                            "issues": [],
                        }
                    )
                }
            }
        ]
    }

    with patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=_fake_response(openai_payload))
    ):
        analyzer = OpenAIVisionAnalyzer(_settings())
        result = await analyzer.analyse(
            image_urls=["https://example.com/photo.webp"], hint="waist beads"
        )

    assert result.item == "waist beads"
    assert result.confidence == 0.88
