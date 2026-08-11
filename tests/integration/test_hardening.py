"""Hardening: rate limit, metrics, request-id smoke."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/14")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings
from app.payments.provider import get_payment_provider

get_settings.cache_clear()
get_payment_provider.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    os.environ["BUYER_RATE_LIMIT_PER_MINUTE"] = "5"
    get_settings.cache_clear()
    get_payment_provider.cache_clear()
    settings = get_settings()
    init_db(settings)
    app = create_app()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    await redis.flushdb()
    app.state.redis = redis
    app.state.settings = settings
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await redis.aclose()
        await dispose_db()
        os.environ.pop("BUYER_RATE_LIMIT_PER_MINUTE", None)
        get_settings.cache_clear()
        get_payment_provider.cache_clear()


@pytest.mark.asyncio
async def test_metrics_endpoint(client: AsyncClient) -> None:
    res = await client.get("/metrics")
    assert res.status_code == 200
    assert b"solai_http" in res.content or "text/plain" in res.headers.get("content-type", "")


@pytest.mark.asyncio
async def test_request_id_header(client: AsyncClient) -> None:
    res = await client.get("/health")
    assert res.status_code == 200
    assert res.headers.get("X-Request-Id")


@pytest.mark.asyncio
async def test_buyer_checkout_rate_limit(client: AsyncClient) -> None:
    statuses = []
    for _ in range(8):
        r = await client.post(
            "/v1/buyer/checkout-sessions",
            json={
                "slug": "nope",
                "productId": "x",
                "variant": "Standard",
                "qty": 1,
                "areaId": "kimironko",
            },
        )
        statuses.append(r.status_code)
    assert 429 in statuses
