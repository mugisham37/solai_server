from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import time_machine
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_redis
from app.models.outbox import OutboxChannel, OutboxMessage


async def _latest_email_body(db_session: AsyncSession, to_email: str) -> str:
    stmt = (
        select(OutboxMessage)
        .where(OutboxMessage.channel == OutboxChannel.email)
        .order_by(OutboxMessage.created_at.desc())
    )
    result = await db_session.execute(stmt)
    for message in result.scalars().all():
        if message.payload.get("to", "").lower() == to_email.lower():
            body: str = message.payload["body"]
            return body
    raise AssertionError(f"No email found for {to_email}")


async def test_password_reset_token_expires(client: AsyncClient, db_session: AsyncSession) -> None:
    email = "resetexpiry@example.com"
    await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Reset Expiry",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    await client.post("/api/v1/auth/password/forgot", json={"email": email})
    body = await _latest_email_body(db_session, email)
    match = re.search(r"token=(\S+)", body)
    assert match is not None
    token = match.group(1)

    with time_machine.travel(datetime.now(UTC) + timedelta(minutes=61)):
        response = await client.post(
            "/api/v1/auth/password/reset",
            json={"token": token, "password": "New-Correct-Horse-99!"},
        )
    assert response.status_code == 422
    assert response.json()["code"] == "auth.reset_invalid"


async def test_password_reset_token_single_use(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    email = "resetsingleuse@example.com"
    await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Reset Single Use",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    await client.post("/api/v1/auth/password/forgot", json={"email": email})
    body = await _latest_email_body(db_session, email)
    match = re.search(r"token=(\S+)", body)
    assert match is not None
    token = match.group(1)

    first = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "password": "New-Correct-Horse-99!"},
    )
    assert first.status_code == 200

    second = await client.post(
        "/api/v1/auth/password/reset",
        json={"token": token, "password": "Another-Correct-Horse-99!"},
    )
    assert second.status_code == 422
    assert second.json()["code"] == "auth.reset_invalid"


async def test_email_verification_code_expires(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    from sqlalchemy import update

    from app.models.verification import EmailVerificationCode

    email = "verifyexpiry@example.com"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Verify Expiry",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    await client.post("/api/v1/auth/email/send-code", headers=headers)
    body = await _latest_email_body(db_session, email)
    match = re.search(r"code is (\d{6})", body)
    assert match is not None
    code = match.group(1)

    # Push the code's own expiry into the past directly, rather than time-travelling the
    # whole process clock — the latter would also expire the short-lived access token above.
    await db_session.execute(
        update(EmailVerificationCode).values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db_session.commit()

    response = await client.post("/api/v1/auth/email/verify", json={"code": code}, headers=headers)
    assert response.status_code == 422
    assert response.json()["code"] == "auth.code_expired"


async def test_email_verification_code_attempts_exceeded(client: AsyncClient) -> None:
    email = "verifyattempts@example.com"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Verify Attempts",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    await client.post("/api/v1/auth/email/send-code", headers=headers)

    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/email/verify", json={"code": "000000"}, headers=headers
        )
        assert response.status_code == 422
        assert response.json()["code"] == "auth.invalid_code"

    sixth = await client.post("/api/v1/auth/email/verify", json={"code": "000000"}, headers=headers)
    assert sixth.status_code == 422
    assert sixth.json()["code"] == "auth.code_attempts_exceeded"


async def test_2fa_challenge_token_expires(client: AsyncClient) -> None:
    import pyotp

    email = "challengeexpiry@example.com"
    password = "Correct-Horse-99!"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Challenge Expiry",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    init = await client.post("/api/v1/auth/2fa/totp/init", headers=headers)
    secret = init.json()["secret"]
    code = pyotp.TOTP(secret).now()
    await client.post("/api/v1/auth/2fa/totp/confirm", json={"code": code}, headers=headers)

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    challenge_token = login.json()["challenge_token"]

    await get_redis().delete(f"2fa_challenge:{challenge_token}")

    response = await client.post(
        "/api/v1/auth/2fa/challenge/totp",
        json={"challenge_token": challenge_token, "code": pyotp.TOTP(secret).now()},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "auth.challenge_expired"


async def test_2fa_challenge_token_consumed_after_success(client: AsyncClient) -> None:
    import pyotp

    email = "challengeconsumed@example.com"
    password = "Correct-Horse-99!"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Challenge Consumed",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    init = await client.post("/api/v1/auth/2fa/totp/init", headers=headers)
    secret = init.json()["secret"]
    code = pyotp.TOTP(secret).now()
    await client.post("/api/v1/auth/2fa/totp/confirm", json={"code": code}, headers=headers)

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    challenge_token = login.json()["challenge_token"]

    first = await client.post(
        "/api/v1/auth/2fa/challenge/totp",
        json={"challenge_token": challenge_token, "code": pyotp.TOTP(secret).now()},
    )
    assert first.status_code == 200

    second = await client.post(
        "/api/v1/auth/2fa/challenge/totp",
        json={"challenge_token": challenge_token, "code": pyotp.TOTP(secret).now()},
    )
    assert second.status_code == 422
    assert second.json()["code"] == "auth.challenge_expired"
