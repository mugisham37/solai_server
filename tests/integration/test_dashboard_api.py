"""Dashboard + ledger integration tests."""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/4")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from app.core.db import dispose_db, get_session_factory, init_db
from app.core.settings import get_settings
from app.otp.fake import DEV_OTP_CODE
from app.services.dashboard import create_held_order

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.redis = redis
    app.state.settings = settings
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await redis.aclose()
        await dispose_db()


async def _published_shop(client: AsyncClient) -> tuple[str, str, str]:
    """Returns draft_id, draft_token, shop_session."""
    phone = f"+250788{secrets.randbelow(10_000_000):07d}"
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    draft_token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": draft_token}

    await client.post("/v1/payout/otp/send", json={"phoneE164": phone, "channel": "sms"})
    await client.post(
        "/v1/payout/otp/verify",
        json={"phoneE164": phone, "code": DEV_OTP_CODE},
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers=headers,
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": f"Shop {secrets.token_hex(2)}",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *111",
                "verifiedHolderName": "U. TEST",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"dash-{draft_id}",
        },
    )
    assert account.json()["ok"] is True, account.text
    shop_session = account.headers["X-Solai-Shop-Session"]

    start = await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
    status = start.json()
    for _ in range(40):
        if status["phase"] != "running":
            break
        await asyncio.sleep(0.25)
        status = (
            await client.get(f"/v1/publish/{draft_id}/status", headers=headers)
        ).json()
    assert status["phase"] == "done", status
    return draft_id, draft_token, shop_session


@pytest.mark.asyncio
async def test_dashboard_home_and_release(client: AsyncClient) -> None:
    draft_id, _draft_token, shop_session = await _published_shop(client)
    shop_headers = {"X-Solai-Shop-Session": shop_session}

    shop = await client.get("/v1/dashboard/shop", headers=shop_headers)
    assert shop.status_code == 200, shop.text
    shop_id = shop.json()["id"]
    assert shop.json()["availableBalance"]["amountMinor"] == 0

    products = await client.get("/v1/dashboard/products", headers=shop_headers)
    assert products.status_code == 200
    assert len(products.json()) >= 1
    product_id = products.json()[0]["id"]

    # Seed a held order via service helper
    factory = get_session_factory()
    async with factory() as session:
        order = await create_held_order(
            session,
            shop_id=shop_id,
            product_id=product_id,
            buyer_name="Jean-Paul K.",
            buyer_area="Kimironko",
            item_minor=8500,
        )
        code = order.delivery_code
        order_id = order.id
        await session.commit()

    needs = await client.get("/v1/dashboard/needs-you-count", headers=shop_headers)
    assert needs.json()["count"] >= 1

    home = await client.get("/v1/dashboard/home", headers=shop_headers)
    assert home.status_code == 200
    assert home.json()["heldBalance"]["amountMinor"] > 0

    wrong = await client.post(
        f"/v1/dashboard/orders/{order_id}/release",
        headers=shop_headers,
        json={"code": "0000"},
    )
    assert wrong.json()["ok"] is False
    assert wrong.json()["error"] == "wrong_code"

    release = await client.post(
        f"/v1/dashboard/orders/{order_id}/release",
        headers=shop_headers,
        json={"code": code},
    )
    assert release.json()["ok"] is True, release.text
    assert release.json()["order"]["status"] == "paid"

    money = await client.get("/v1/dashboard/money", headers=shop_headers)
    assert money.json()["availableBalance"]["amountMinor"] > 0
    assert len(money.json()["payouts"]) >= 1

    # Idempotent second release
    again = await client.post(
        f"/v1/dashboard/orders/{order_id}/release",
        headers=shop_headers,
        json={"code": code},
    )
    assert again.json()["ok"] is True

    plan = await client.post(
        "/v1/dashboard/plan",
        headers=shop_headers,
        json={"plan": "plus"},
    )
    assert plan.json()["ok"] is True
    assert plan.json()["shop"]["plan"] == "plus"

    boost = await client.post(
        "/v1/dashboard/boost",
        headers=shop_headers,
        json={"productId": product_id, "budgetMinor": 5000},
    )
    assert boost.json()["ok"] is True


@pytest.mark.asyncio
async def test_dashboard_release_rate_limited(client: AsyncClient) -> None:
    """Matches frontend RATE_LIMITS.deliveryCodePerOrder (10 attempts / 15 min)."""
    draft_id, _draft_token, shop_session = await _published_shop(client)
    shop_headers = {"X-Solai-Shop-Session": shop_session}

    shop = await client.get("/v1/dashboard/shop", headers=shop_headers)
    shop_id = shop.json()["id"]
    products = await client.get("/v1/dashboard/products", headers=shop_headers)
    product_id = products.json()[0]["id"]

    factory = get_session_factory()
    async with factory() as session:
        order = await create_held_order(
            session,
            shop_id=shop_id,
            product_id=product_id,
            buyer_name="Rate Limit Test",
            buyer_area="Kimironko",
            item_minor=8500,
        )
        order_id = order.id
        await session.commit()

    for _ in range(10):
        resp = await client.post(
            f"/v1/dashboard/orders/{order_id}/release",
            headers=shop_headers,
            json={"code": "0000"},
        )
        assert resp.json()["error"] == "wrong_code", resp.text

    limited = await client.post(
        f"/v1/dashboard/orders/{order_id}/release",
        headers=shop_headers,
        json={"code": "0000"},
    )
    assert limited.json()["ok"] is False
    assert limited.json()["error"] == "rate_limited", limited.text
    assert limited.json()["retryAfterMs"] > 0
