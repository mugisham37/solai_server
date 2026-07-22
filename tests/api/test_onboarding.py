from __future__ import annotations

from httpx import AsyncClient


async def test_onboarding_incomplete_by_default(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Onboard Me",
            "email": "onboard@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    assert register.status_code == 201
    assert register.json()["user"]["onboarding_completed"] is False


async def test_complete_onboarding_is_idempotent(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Onboard Me",
            "email": "onboard2@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    first = await client.post("/api/v1/users/me/onboarding/complete", headers=headers)
    assert first.status_code == 200
    assert first.json()["onboarding_completed"] is True

    second = await client.post("/api/v1/users/me/onboarding/complete", headers=headers)
    assert second.status_code == 200
    assert second.json()["onboarding_completed"] is True

    profile = await client.get("/api/v1/users/me", headers=headers)
    assert profile.json()["onboarding_completed"] is True
