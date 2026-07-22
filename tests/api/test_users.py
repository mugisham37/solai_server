from __future__ import annotations

from httpx import AsyncClient


async def test_get_me_returns_profile(client: AsyncClient) -> None:
    email = "getme@example.com"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Get Me",
            "email": email,
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]

    response = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["email"] == email
    assert response.json()["full_name"] == "Get Me"


async def test_patch_me_updates_full_name(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Original Name",
            "email": "patchme@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.patch(
        "/api/v1/users/me", json={"full_name": "Updated Name"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["full_name"] == "Updated Name"

    check = await client.get("/api/v1/users/me", headers=headers)
    assert check.json()["full_name"] == "Updated Name"


async def test_change_password_requires_current_password_and_revokes_other_sessions(
    client: AsyncClient,
) -> None:
    email = "changepassword@example.com"
    password = "Correct-Horse-99!"
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Change Password",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    token = register.json()["access_token"]
    cookie = register.cookies.get("solai_refresh")
    headers = {"Authorization": f"Bearer {token}"}
    current_session_cookies = {"solai_refresh": cookie}

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    before = await client.get("/api/v1/sessions", headers=headers, cookies=current_session_cookies)
    assert len(before.json()) == 2

    wrong_current = await client.post(
        "/api/v1/users/me/password",
        json={"current_password": "wrong-password", "new_password": "New-Correct-Horse-99!"},
        headers=headers,
        cookies=current_session_cookies,
    )
    assert wrong_current.status_code == 401

    changed = await client.post(
        "/api/v1/users/me/password",
        json={"current_password": password, "new_password": "New-Correct-Horse-99!"},
        headers=headers,
        cookies=current_session_cookies,
    )
    assert changed.status_code == 200

    after = await client.get("/api/v1/sessions", headers=headers, cookies=current_session_cookies)
    assert len(after.json()) == 1
    assert after.json()[0]["is_current"] is True

    old_password_login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert old_password_login.status_code == 401

    new_password_login = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "New-Correct-Horse-99!"}
    )
    assert new_password_login.status_code == 200
