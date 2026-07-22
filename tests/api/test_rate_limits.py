from __future__ import annotations

from datetime import UTC, datetime, timedelta

import time_machine
from httpx import AsyncClient

from app.db.session import get_redis


async def _register(client: AsyncClient, email: str, password: str = "Correct-Horse-99!") -> str:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Rate Limit Test",
            "email": email,
            "password": password,
            "terms_accepted": True,
        },
    )
    assert response.status_code == 201
    data: str = response.json()["access_token"]
    return data


async def test_login_account_lockout_trips_after_five_failures(client: AsyncClient) -> None:
    email = "lockout@example.com"
    await _register(client, email)

    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert response.status_code == 401

    locked = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Correct-Horse-99!"}
    )
    assert locked.status_code == 429
    assert locked.json()["code"] == "auth.account_locked"
    assert locked.json()["retry_after"] > 0


async def _clear_flat_limiters() -> None:
    # The escalation test only cares about the lockout mechanism (login_fail /
    # login_lockout_level / login_locked keys). The flat IP- and account-level rate
    # limiters use real Redis TTLs (unaffected by time-machine) and would otherwise
    # trip first, purely because these calls all happen within milliseconds of real
    # wall-clock time. Clear them between simulated "tiers" so only lockout escalation
    # is under test here; both limiters have their own dedicated tests elsewhere.
    redis = get_redis()
    for pattern in ("login:ip:*", "login:account:*"):
        async for key in redis.scan_iter(pattern):
            await redis.delete(key)


async def _clear_lockout_gate() -> None:
    # Deletes only the active-lock flag, simulating its real TTL having elapsed, so a
    # deliberate failing attempt can get through and (re-)trigger the next escalation
    # tier. Must never be called between that failing attempt and the tier-check right
    # after it, since that failure is what sets the *next* lock we intend to assert on.
    redis = get_redis()
    async for key in redis.scan_iter("login_locked:*"):
        await redis.delete(key)


async def test_login_lockout_escalates_across_tiers(client: AsyncClient) -> None:
    email = "escalate@example.com"
    password = "Correct-Horse-99!"
    await _register(client, email, password)

    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert response.status_code == 401

    tier1 = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert tier1.status_code == 429
    assert 1 <= tier1.json()["retry_after"] <= 60

    # Advance 61 seconds past the first (60s) tier and force one more failure.
    with time_machine.travel(datetime.now(UTC) + timedelta(seconds=61)):
        await _clear_lockout_gate()
        await _clear_flat_limiters()
        fail_again = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert fail_again.status_code == 401
        await _clear_flat_limiters()
        tier2 = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert tier2.status_code == 429
        assert 250 <= tier2.json()["retry_after"] <= 300

    # Advance past the second (300s) tier and force one more failure -> 900s tier.
    with time_machine.travel(datetime.now(UTC) + timedelta(seconds=61 + 301)):
        await _clear_lockout_gate()
        await _clear_flat_limiters()
        fail_again2 = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert fail_again2.status_code == 401
        await _clear_flat_limiters()
        tier3 = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert tier3.status_code == 429
        assert 850 <= tier3.json()["retry_after"] <= 900

    # Advance past the third (900s) tier and force one more failure -> stays capped at 900s.
    with time_machine.travel(datetime.now(UTC) + timedelta(seconds=61 + 301 + 901)):
        await _clear_lockout_gate()
        await _clear_flat_limiters()
        fail_again3 = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": "wrong-password"}
        )
        assert fail_again3.status_code == 401
        await _clear_flat_limiters()
        tier4 = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert tier4.status_code == 429
        assert 850 <= tier4.json()["retry_after"] <= 900


async def test_login_account_rate_limit_independent_of_lockout(client: AsyncClient) -> None:
    email = "flatlimit@example.com"
    password = "Correct-Horse-99!"
    await _register(client, email, password)

    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
        assert response.status_code == 200

    sixth = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert sixth.status_code == 429
    assert sixth.json()["code"] != "auth.account_locked"


async def test_login_ip_rate_limit_trips_at_ten(client: AsyncClient) -> None:
    for i in range(10):
        response = await client.post(
            "/api/v1/auth/login",
            json={"email": f"unknown{i}@example.com", "password": "wrong-password"},
        )
        assert response.status_code == 401

    eleventh = await client.post(
        "/api/v1/auth/login",
        json={"email": "unknown10@example.com", "password": "wrong-password"},
    )
    assert eleventh.status_code == 429


async def test_register_rate_limit_per_ip(client: AsyncClient) -> None:
    for i in range(5):
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "name": "Reg Limit",
                "email": f"reglimit{i}@example.com",
                "password": "Correct-Horse-99!",
                "terms_accepted": True,
            },
        )
        assert response.status_code == 201

    sixth = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Reg Limit",
            "email": "reglimit5@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    assert sixth.status_code == 429


async def test_forgot_password_email_cooldown(client: AsyncClient) -> None:
    email = "cooldown@example.com"
    first = await client.post("/api/v1/auth/password/forgot", json={"email": email})
    assert first.status_code == 200

    second = await client.post("/api/v1/auth/password/forgot", json={"email": email})
    assert second.status_code == 429


async def test_forgot_password_ip_rate_limit(client: AsyncClient) -> None:
    for i in range(5):
        response = await client.post(
            "/api/v1/auth/password/forgot", json={"email": f"forgot{i}@example.com"}
        )
        assert response.status_code == 200

    sixth = await client.post("/api/v1/auth/password/forgot", json={"email": "forgot5@example.com"})
    assert sixth.status_code == 429


async def test_email_verification_send_code_cooldown(client: AsyncClient) -> None:
    token = await _register(client, "verifycooldown@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    first = await client.post("/api/v1/auth/email/send-code", headers=headers)
    assert first.status_code == 200

    second = await client.post("/api/v1/auth/email/send-code", headers=headers)
    assert second.status_code == 429


async def test_sms_init_daily_cap(client: AsyncClient) -> None:
    token = await _register(client, "smsdaily@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    for i in range(5):
        response = await client.post(
            "/api/v1/auth/2fa/sms/init",
            json={"phone": f"78800000{i}"},
            headers=headers,
        )
        assert response.status_code == 200

    sixth = await client.post(
        "/api/v1/auth/2fa/sms/init",
        json={"phone": "788000009"},
        headers=headers,
    )
    assert sixth.status_code == 429
    assert sixth.json()["code"] == "auth.sms_daily_limit"


async def test_2fa_challenge_attempts_exceeded(client: AsyncClient) -> None:
    import pyotp

    email = "challengeattempts@example.com"
    password = "Correct-Horse-99!"
    token = await _register(client, email, password)
    headers = {"Authorization": f"Bearer {token}"}

    init = await client.post("/api/v1/auth/2fa/totp/init", headers=headers)
    secret = init.json()["secret"]
    code = pyotp.TOTP(secret).now()
    confirm = await client.post(
        "/api/v1/auth/2fa/totp/confirm", json={"code": code}, headers=headers
    )
    assert confirm.status_code == 200

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    challenge_token = login.json()["challenge_token"]

    for _ in range(4):
        response = await client.post(
            "/api/v1/auth/2fa/challenge/totp",
            json={"challenge_token": challenge_token, "code": "000000"},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "auth.invalid_code"

    fifth = await client.post(
        "/api/v1/auth/2fa/challenge/totp",
        json={"challenge_token": challenge_token, "code": "000000"},
    )
    assert fifth.status_code == 422
    assert fifth.json()["code"] == "auth.challenge_attempts_exceeded"

    correct_code = pyotp.TOTP(secret).now()
    sixth = await client.post(
        "/api/v1/auth/2fa/challenge/totp",
        json={"challenge_token": challenge_token, "code": correct_code},
    )
    assert sixth.status_code == 422
    assert sixth.json()["code"] == "auth.challenge_expired"


async def test_refresh_rate_limit_per_family(client: AsyncClient) -> None:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Refresh Limit",
            "email": "refreshlimit@example.com",
            "password": "Correct-Horse-99!",
            "terms_accepted": True,
        },
    )
    cookie = register.cookies.get("solai_refresh")

    hit_limit = False
    for _ in range(31):
        response = await client.post("/api/v1/auth/refresh", cookies={"solai_refresh": cookie})
        if response.status_code == 429:
            hit_limit = True
            break
        assert response.status_code == 200
        cookie = response.cookies.get("solai_refresh")

    assert hit_limit
