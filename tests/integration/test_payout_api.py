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


@pytest.mark.asyncio
async def test_sign_in_resumes_existing_shop_session(client: AsyncClient) -> None:
    """A phone number with an existing shop can sign back in — send OTP,
    verify via POST /v1/payout/session (not /account), and use the minted
    session for an authenticated dashboard call — without re-entering any
    payout details."""
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    draft_token = create.headers["X-Solai-Draft-Token"]
    phone = f"+250788{secrets.randbelow(10_000_000):07d}"

    await client.post("/v1/payout/otp/send", json={"phoneE164": phone, "channel": "sms"})
    await client.post(
        "/v1/payout/otp/verify", json={"phoneE164": phone, "code": DEV_OTP_CODE}
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers={"X-Solai-Draft-Token": draft_token},
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": "Returning Seller Co",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *099",
                "verifiedHolderName": "U. AMARA",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"idem-signin-{draft_id}",
        },
    )
    assert account.json()["ok"] is True, account.text
    account_id = account.json()["accountId"]
    first_session_token = account.headers["X-Solai-Shop-Session"]

    # Nothing in solai_server invalidates the session created above just
    # because a new one is minted — sign-in composes with create_account's
    # identity model rather than replacing it. (Wrong-code rejection isn't
    # re-tested here: sign_in delegates to the same OtpService.verify
    # already covered by test_payout_account_flow, not a fork of it.)
    #
    # The account-creation verify above already consumed that OTP challenge,
    # and a fresh send is normally blocked by OTP_RESEND_SECONDS — clear the
    # cooldown key directly rather than sleeping 30s in a test.
    from redis.asyncio import Redis as _Redis

    redis = _Redis.from_url(get_settings().redis_url, decode_responses=True)
    await redis.delete(f"otp:cooldown:{phone}")
    await redis.aclose()

    # purpose="signin": plain purpose="signup" /otp/send refuses to send to
    # an already-registered phone (that's what stops someone re-registering
    # a used number) — sign-in needs the opposite guard.
    resend = await client.post(
        "/v1/payout/otp/send",
        json={"phoneE164": phone, "channel": "sms", "purpose": "signin"},
    )
    assert resend.json()["ok"] is True, resend.text
    signed_in = await client.post(
        "/v1/payout/session", json={"phoneE164": phone, "code": DEV_OTP_CODE}
    )
    assert signed_in.status_code == 200, signed_in.text
    signed_in_body = signed_in.json()
    assert signed_in_body["ok"] is True, signed_in_body
    assert signed_in_body["accountId"] == account_id
    assert signed_in_body["shopSlug"]

    # Session cookie/header shape is byte-for-byte consistent with
    # create_account's: same cookie name/flags, same response header.
    new_session_token = signed_in.headers["X-Solai-Shop-Session"]
    assert new_session_token != first_session_token
    cookie_header = signed_in.headers["set-cookie"]
    assert cookie_header.startswith(f"solai_shop_session={new_session_token}")
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header
    assert "Path=/" in cookie_header
    assert "Max-Age=2592000" in cookie_header

    # The new session actually authenticates a dashboard call.
    dash = await client.get(
        "/v1/dashboard/home", headers={"X-Solai-Shop-Session": new_session_token}
    )
    assert dash.status_code == 200, dash.text
    assert dash.json()["shop"]["name"] == "Returning Seller Co"

    # A phone with no shop at all gets a clean "not_found", not a 500 or a
    # generic "invalid" that would read as a wrong code.
    unknown_phone = f"+250788{secrets.randbelow(10_000_000):07d}"
    await client.post(
        "/v1/payout/otp/send", json={"phoneE164": unknown_phone, "channel": "sms"}
    )
    no_shop = await client.post(
        "/v1/payout/session", json={"phoneE164": unknown_phone, "code": DEV_OTP_CODE}
    )
    assert no_shop.json() == {"ok": False, "code": "not_found", "message": "No shop found for this phone number", "attemptsRemaining": None, "lockoutUntil": None}
