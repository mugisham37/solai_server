"""Redis-backed OTP challenge + rate limits (server-authoritative)."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from redis.asyncio import Redis

from app.otp.fake import DEV_OTP_CODE, FakeOtpProvider
from app.otp.interfaces import OtpProvider
from app.schemas.payout import (
    OTP_LOCKOUT_MINUTES,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_SECONDS,
    SendOtpFail,
    SendOtpOk,
    SendOtpResult,
    VerifyOtpFail,
    VerifyOtpOk,
    VerifyOtpResult,
)

# assumed default — confirm before public launch (§10: production OTP rate
# limits). Matches frontend lib/rate-limit.ts — keep both in sync.
OTP_SEND_PER_PHONE = 3
OTP_SEND_WINDOW_SECONDS = 60 * 60
OTP_SEND_PER_IP = 20
OTP_VERIFY_PER_PHONE = 10


class OtpService:
    def __init__(
        self,
        redis: Redis,
        provider: OtpProvider | None = None,
        *,
        use_dev_code: bool = True,
    ) -> None:
        self._redis = redis
        self._provider = provider or FakeOtpProvider()
        self._use_dev_code = use_dev_code

    async def send(
        self,
        phone_e164: str,
        channel: Literal["sms", "voice"],
        *,
        ip: str | None = None,
        purpose: Literal["signup", "signin"] = "signup",
        phone_registered: bool = False,
    ) -> SendOtpResult:
        if purpose == "signup" and phone_registered:
            return SendOtpFail(code="in_use", message="Phone already registered")
        if purpose == "signin" and not phone_registered:
            return SendOtpFail(code="not_found", message="No shop found for this phone number")

        if await self._is_locked(phone_e164):
            until = await self._lockout_until(phone_e164)
            return SendOtpFail(code="rate_limited", message=f"Locked until {until}")

        if not await self._allow_send(phone_e164, ip):
            return SendOtpFail(code="rate_limited", message="Too many OTP requests")

        # Resend cooldown
        cooldown_key = f"otp:cooldown:{phone_e164}"
        if await self._redis.exists(cooldown_key):
            return SendOtpFail(code="rate_limited", message="Wait before resending")

        code = DEV_OTP_CODE if self._use_dev_code else f"{secrets.randbelow(1_000_000):06d}"
        challenge = {
            "code": code,
            "attempts": 0,
            "channel": channel,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await self._redis.setex(
            f"otp:challenge:{phone_e164}",
            OTP_LOCKOUT_MINUTES * 60,
            json.dumps(challenge),
        )
        await self._redis.setex(cooldown_key, OTP_RESEND_SECONDS, "1")

        sent = await self._provider.send_otp(phone_e164, code, channel)
        if not sent.ok:
            return SendOtpFail(code="error", message=sent.error or "OTP send failed")
        return SendOtpOk()

    async def verify(self, phone_e164: str, code: str) -> VerifyOtpResult:
        if await self._is_locked(phone_e164):
            until = await self._lockout_until(phone_e164)
            return VerifyOtpFail(code="locked", lockoutUntil=until)

        if not await self._allow_verify(phone_e164):
            return VerifyOtpFail(code="rate_limited")

        raw = await self._redis.get(f"otp:challenge:{phone_e164}")
        if not raw:
            return VerifyOtpFail(code="expired")

        challenge = json.loads(raw)
        attempts = int(challenge.get("attempts", 0))
        if attempts >= OTP_MAX_ATTEMPTS:
            await self._lock(phone_e164)
            until = await self._lockout_until(phone_e164)
            return VerifyOtpFail(code="locked", lockoutUntil=until, attemptsRemaining=0)

        if not secrets.compare_digest(str(challenge["code"]), code.strip()):
            attempts += 1
            challenge["attempts"] = attempts
            ttl = await self._redis.ttl(f"otp:challenge:{phone_e164}")
            await self._redis.setex(
                f"otp:challenge:{phone_e164}",
                max(ttl, 1),
                json.dumps(challenge),
            )
            remaining = OTP_MAX_ATTEMPTS - attempts
            if remaining <= 0:
                await self._lock(phone_e164)
                until = await self._lockout_until(phone_e164)
                return VerifyOtpFail(code="locked", lockoutUntil=until, attemptsRemaining=0)
            return VerifyOtpFail(code="invalid", attemptsRemaining=remaining)

        await self._redis.delete(f"otp:challenge:{phone_e164}")
        await self._redis.setex(
            f"otp:verified:{phone_e164}",
            30 * 60,
            datetime.now(timezone.utc).isoformat(),
        )
        return VerifyOtpOk()

    async def is_phone_verified(self, phone_e164: str) -> bool:
        return bool(await self._redis.exists(f"otp:verified:{phone_e164}"))

    async def _allow_send(self, phone: str, ip: str | None) -> bool:
        phone_ok = await self._hit(
            f"otp:send:phone:{phone}", OTP_SEND_PER_PHONE, OTP_SEND_WINDOW_SECONDS
        )
        if not phone_ok:
            return False
        if ip:
            return await self._hit(f"otp:send:ip:{ip}", OTP_SEND_PER_IP, OTP_SEND_WINDOW_SECONDS)
        return True

    async def _allow_verify(self, phone: str) -> bool:
        return await self._hit(
            f"otp:verify:phone:{phone}", OTP_VERIFY_PER_PHONE, OTP_SEND_WINDOW_SECONDS
        )

    async def _hit(self, key: str, limit: int, window: int) -> bool:
        count = await self._redis.incr(key)
        if count == 1:
            await self._redis.expire(key, window)
        return count <= limit

    async def _lock(self, phone: str) -> None:
        until = datetime.now(timezone.utc) + timedelta(minutes=OTP_LOCKOUT_MINUTES)
        await self._redis.setex(
            f"otp:lock:{phone}",
            OTP_LOCKOUT_MINUTES * 60,
            until.isoformat(),
        )

    async def _is_locked(self, phone: str) -> bool:
        return bool(await self._redis.exists(f"otp:lock:{phone}"))

    async def _lockout_until(self, phone: str) -> str | None:
        return await self._redis.get(f"otp:lock:{phone}")
