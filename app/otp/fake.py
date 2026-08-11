"""Fake OTP provider — logs code; always succeeds. Dev OTP is fixed for tests."""

from __future__ import annotations

from typing import Literal

from app.core.logging import get_logger
from app.otp.interfaces import OtpSendResult

logger = get_logger(__name__)

# Documented test code — never used in production provider adapters.
DEV_OTP_CODE = "508312"


class FakeOtpProvider:
    async def send_otp(
        self, phone_e164: str, code: str, channel: Literal["sms", "voice"]
    ) -> OtpSendResult:
        logger.info("fake_otp_sent", phone=phone_e164, channel=channel, code=code)
        return OtpSendResult(ok=True, provider_ref=f"fake-{phone_e164[-4:]}")
