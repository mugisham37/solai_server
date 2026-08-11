import os
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import secrets

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/2")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings
from app.otp.fake import DEV_OTP_CODE

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    # Lifespan not run — attach redis manually for OTP.
    from redis.asyncio import Redis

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


@pytest.mark.asyncio
async def test_payout_account_flow(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    phone = f"+250788{secrets.randbelow(10_000_000):07d}"

    check = await client.get(f"/v1/payout/phone/{phone}")
    assert check.json()["registered"] is False

    send = await client.post(
        "/v1/payout/otp/send",
        json={"phoneE164": phone, "channel": "sms"},
    )
    assert send.status_code == 200
    assert send.json()["ok"] is True

    bad = await client.post(
        "/v1/payout/otp/verify",
        json={"phoneE164": phone, "code": "000000"},
    )
    assert bad.json()["ok"] is False
    assert bad.json()["code"] == "invalid"

    good = await client.post(
        "/v1/payout/otp/verify",
        json={"phoneE164": phone, "code": DEV_OTP_CODE},
    )
    assert good.json()["ok"] is True

    enquiry = await client.post(
        "/v1/payout/name-enquiry",
        json={
            "countryCode": "RW",
            "currency": "RWF",
            "destinationKind": "wallet",
            "walletMode": "same",
            "phoneE164": phone,
            "detectedNetworkId": "mtn",
        },
    )
    assert enquiry.status_code == 200
    assert enquiry.json()["holderName"]

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": "Amara Beads",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *099",
                "verifiedHolderName": "U. AMARA",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"idem-{draft_id}",
        },
    )
    assert account.status_code == 200, account.text
    body = account.json()
    assert body["ok"] is True
    assert body["shopSlug"]
    assert account.headers.get("X-Solai-Shop-Session")

    # Idempotent retry
    again = await client.post(
        "/v1/payout/account",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": "Amara Beads",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *099",
                "verifiedHolderName": "U. AMARA",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"idem-{draft_id}",
        },
    )
    assert again.json()["ok"] is True
    assert again.json()["accountId"] == body["accountId"]

    registered = await client.get(f"/v1/payout/phone/{phone}")
    assert registered.json()["registered"] is True
