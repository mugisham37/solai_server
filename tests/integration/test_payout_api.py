import os
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import secrets

import pytest
from httpx import ASGITransport, AsyncClient

# Common env defaults come from tests/conftest.py, imported before this
# module. Only this file's own REDIS_URL is set here.
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/2")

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
    # Server-authoritative so the frontend's resend countdown can't drift
    # from what OTP_RESEND_SECONDS actually enforces.
    assert send.json()["resendAfterSeconds"] == 30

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
    check_body = registered.json()
    assert check_body["registered"] is True
    # The "already registered" screen shows these; they have to be real, so an
    # unpublished shop is honestly zero products rather than a filler count.
    assert check_body["shopName"] == "Amara Beads"
    assert check_body["productCount"] == 0
    assert datetime.fromisoformat(check_body["joinedAt"]) <= datetime.now(timezone.utc)
