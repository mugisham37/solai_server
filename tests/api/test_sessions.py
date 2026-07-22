from __future__ import annotations

from httpx import AsyncClient


async def _register(client: AsyncClient, email: str) -> tuple[str, str]:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Session Test",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    assert response.status_code == 201
    data = response.json()
    return data["access_token"], response.cookies.get("solai_refresh")


async def test_list_sessions_shows_current(client: AsyncClient) -> None:
    token, cookie = await _register(client, "listsessions@example.com")
    response = await client.get(
        "/api/v1/sessions",
        headers={"Authorization": f"Bearer {token}"},
        cookies={"solai_refresh": cookie},
    )
    assert response.status_code == 200
    sessions = response.json()
    assert len(sessions) == 1
    assert sessions[0]["is_current"] is True


async def test_revoke_session_removes_it(client: AsyncClient) -> None:
    email = "revokesession@example.com"
    token, _ = await _register(client, email)
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Correct-Horse-99!"}
    )
    assert login.status_code == 200

    headers = {"Authorization": f"Bearer {token}"}
    before = await client.get("/api/v1/sessions", headers=headers)
    assert len(before.json()) == 2

    target_id = before.json()[0]["id"]
    revoke = await client.delete(f"/api/v1/sessions/{target_id}", headers=headers)
    assert revoke.status_code == 204

    after = await client.get("/api/v1/sessions", headers=headers)
    assert len(after.json()) == 1


async def test_revoke_other_sessions_keeps_current_active(client: AsyncClient) -> None:
    email = "revokeothers@example.com"
    token, cookie = await _register(client, email)
    login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Correct-Horse-99!"}
    )
    assert login.status_code == 200

    headers = {"Authorization": f"Bearer {token}"}
    revoke = await client.delete(
        "/api/v1/sessions", headers=headers, cookies={"solai_refresh": cookie}
    )
    assert revoke.status_code == 204

    after = await client.get("/api/v1/sessions", headers=headers, cookies={"solai_refresh": cookie})
    remaining = after.json()
    assert len(remaining) == 1
    assert remaining[0]["is_current"] is True
