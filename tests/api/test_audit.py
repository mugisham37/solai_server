from __future__ import annotations

from httpx import AsyncClient


async def test_list_audit_returns_events_after_login(client: AsyncClient) -> None:
    email = "auditlist@example.com"
    password = "Correct-Horse-99!"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Audit List",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]

    await client.post("/api/v1/auth/login", json={"email": email, "password": password})

    response = await client.get("/api/v1/audit", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] >= 2
    actions = [item["action"] for item in body["items"]]
    assert "auth.register" in actions
    assert "auth.login.success" in actions


async def test_audit_requires_authentication(client: AsyncClient) -> None:
    response = await client.get("/api/v1/audit")
    assert response.status_code == 401
