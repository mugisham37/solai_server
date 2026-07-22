from __future__ import annotations

import re

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outbox import OutboxChannel, OutboxMessage


async def _latest_sms_code(db_session: AsyncSession, phone: str) -> str:
    stmt = (
        select(OutboxMessage)
        .where(OutboxMessage.channel == OutboxChannel.sms)
        .order_by(OutboxMessage.created_at.desc())
    )
    result = await db_session.execute(stmt)
    messages = list(result.scalars().all())
    for message in messages:
        if message.payload.get("to") == phone:
            match = re.search(r"(\d{6})", message.payload["body"])
            assert match is not None
            return match.group(1)
    raise AssertionError(f"No SMS message found for {phone}")


async def test_sms_2fa_setup_and_login_challenge_end_to_end(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    email = "sms2fa@example.com"
    password = "Correct-Horse-99!"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "SMS 2FA",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    assert register.status_code == 201
    token = register.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    phone = "+250788111222"

    init = await client.post(
        "/api/v1/auth/2fa/sms/init", json={"phone": "788111222"}, headers=headers
    )
    assert init.status_code == 200

    setup_code = await _latest_sms_code(db_session, phone)
    confirm = await client.post(
        "/api/v1/auth/2fa/sms/confirm", json={"code": setup_code}, headers=headers
    )
    assert confirm.status_code == 200
    assert len(confirm.json()["recovery_codes"]) == 10

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    body = login.json()
    assert body["methods"] == ["sms"]
    challenge_token = body["challenge_token"]

    send = await client.post(
        "/api/v1/auth/2fa/challenge/sms/send", json={"challenge_token": challenge_token}
    )
    assert send.status_code == 200

    challenge_code = await _latest_sms_code(db_session, phone)
    verify = await client.post(
        "/api/v1/auth/2fa/challenge/sms/verify",
        json={"challenge_token": challenge_token, "code": challenge_code},
    )
    assert verify.status_code == 200
    assert verify.json()["access_token"]
    assert verify.json()["user"]["email"] == email
