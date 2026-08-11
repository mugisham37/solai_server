import asyncio
import json
import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/1")
os.environ.setdefault("GENERATION_INLINE", "true")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await dispose_db()


async def _read_sse_result(response: object) -> dict:
    """Parse httpx streaming response for the final result event."""
    assert hasattr(response, "aiter_lines")
    event_name = "message"
    data_lines: list[str] = []
    final: dict | None = None
    async for line in response.aiter_lines():  # type: ignore[attr-defined]
        if line.startswith("event:"):
            event_name = line[6:].strip()
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
        elif line == "":
            if data_lines:
                payload = json.loads("\n".join(data_lines))
                if event_name == "result" or payload.get("type") == "result":
                    final = payload.get("result", payload)
                    break
            event_name = "message"
            data_lines = []
    assert final is not None, "No result event in SSE stream"
    return final


@pytest.mark.asyncio
async def test_analyse_happy_path(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers=headers,
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "beaded bracelet",
        },
        timeout=30.0,
    ) as response:
        assert response.status_code == 200, await response.aread()
        result = await _read_sse_result(response)

    assert result["outcome"] == "draft"
    assert result["draft"]["id"] == draft_id
    assert result["draft"]["title"]["en"]
    assert result["allowanceRemaining"] == 4


@pytest.mark.asyncio
async def test_analyse_blocked(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "nike original sneakers",
        },
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)

    assert result["outcome"] == "blocked"
    assert "rule" in result


@pytest.mark.asyncio
async def test_analyse_unclear_no_images(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={"draftId": draft_id, "imageUrls": [], "descriptionOnly": True},
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)

    assert result["outcome"] == "unclear"
