from __future__ import annotations

from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace import TeamRole, WorkspaceMembership


@pytest.mark.asyncio
async def test_register_provisions_workspace(client: AsyncClient, db_session: AsyncSession) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Jane Merchant",
            "email": "jane@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
            "marketing_opt_in": False,
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["user"]["email"] == "jane@example.com"
    assert data["workspace"]["name"] == "Jane Merchant's Workspace"
    assert data["access_token"]
    assert "solai_refresh" in response.cookies

    user_id = UUID(data["user"]["id"])
    result = await db_session.execute(
        select(WorkspaceMembership).where(WorkspaceMembership.user_id == user_id)
    )
    memberships = list(result.scalars().all())
    assert len(memberships) == 1
    assert memberships[0].role == TeamRole.Owner


@pytest.mark.asyncio
async def test_login_enumeration_safe(client: AsyncClient) -> None:
    missing = await client.post(
        "/api/v1/auth/login",
        json={"email": "missing@example.com", "password": "wrong-password"},
    )
    await client.post(
        "/api/v1/auth/register",
        json={
            "name": "John Doe",
            "email": "john@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    wrong = await client.post(
        "/api/v1/auth/login",
        json={"email": "john@example.com", "password": "wrong-password"},
    )
    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert missing.json()["detail"] == wrong.json()["detail"]


@pytest.mark.asyncio
async def test_forgot_password_enumeration_safe(client: AsyncClient) -> None:
    known = await client.post("/api/v1/auth/password/forgot", json={"email": "john@example.com"})
    unknown = await client.post("/api/v1/auth/password/forgot", json={"email": "ghost@example.com"})
    assert known.status_code == 200
    assert unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"]


@pytest.mark.asyncio
async def test_refresh_reuse_revokes_family(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Reuse Test",
            "email": "reuse@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    cookie = register.cookies.get("solai_refresh")
    first_refresh = await client.post("/api/v1/auth/refresh", cookies={"solai_refresh": cookie})
    assert first_refresh.status_code == 200
    reused = await client.post("/api/v1/auth/refresh", cookies={"solai_refresh": cookie})
    assert reused.status_code == 401


@pytest.mark.asyncio
async def test_recovery_code_single_use(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Recovery Test",
            "email": "recovery@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]
    init = await client.post(
        "/api/v1/auth/2fa/totp/init", headers={"Authorization": f"Bearer {token}"}
    )
    assert init.status_code == 200
    secret = init.json()["secret"]
    import pyotp

    code = pyotp.TOTP(secret).now()
    confirm = await client.post(
        "/api/v1/auth/2fa/totp/confirm",
        json={"code": code},
        headers={"Authorization": f"Bearer {token}"},
    )
    recovery_codes = confirm.json()["recovery_codes"]
    assert len(recovery_codes) == 10

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "recovery@example.com", "password": "Correct-Horse-99!"},
    )
    challenge_token = login.json()["challenge_token"]
    first = await client.post(
        "/api/v1/auth/2fa/challenge/recovery",
        json={"challenge_token": challenge_token, "code": recovery_codes[0]},
    )
    assert first.status_code == 200

    login2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "recovery@example.com", "password": "Correct-Horse-99!"},
    )
    challenge_token2 = login2.json()["challenge_token"]
    second = await client.post(
        "/api/v1/auth/2fa/challenge/recovery",
        json={"challenge_token": challenge_token2, "code": recovery_codes[0]},
    )
    assert second.status_code == 422


@pytest.mark.asyncio
async def test_weak_password_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Weak Pass",
            "email": "weak@example.com",
            "password": "password",
            "terms_accepted": True,
        },
    )
    assert response.status_code == 422
