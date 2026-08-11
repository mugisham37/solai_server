"""Unit tests for live OTP provider adapters and the fallback chain — HTTP mocked."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.settings import Settings
from app.otp.fallback import FallbackOtpProvider
from app.otp.interfaces import OtpSendResult
from app.otp.providers.africas_talking import AfricasTalkingOtpProvider
from app.otp.providers.twilio import TwilioOtpProvider


def _settings(**overrides) -> Settings:
    defaults = {
        "app_secret_key": "dev-secret-key-please-change-1234567890",
        "africas_talking_username": "sandbox",
        "africas_talking_api_key": "test-at-key",
        "twilio_account_sid": "ACtest",
        "twilio_auth_token": "test-token",
        "twilio_from_number": "+15550001111",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _resp(json_body: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_body
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = Exception(f"HTTP {status_code}")
    return resp


@pytest.mark.asyncio
async def test_africas_talking_sms_success() -> None:
    payload = {
        "SMSMessageData": {
            "Recipients": [{"status": "Success", "messageId": "ATXid_123"}]
        }
    }
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = AfricasTalkingOtpProvider(_settings())
        result = await provider.send_otp("+250788123456", "508312", "sms")
    assert result.ok is True
    assert result.provider_ref == "ATXid_123"


@pytest.mark.asyncio
async def test_africas_talking_voice_unsupported() -> None:
    provider = AfricasTalkingOtpProvider(_settings())
    result = await provider.send_otp("+250788123456", "508312", "voice")
    assert result.ok is False
    assert "voice" in (result.error or "").lower()


@pytest.mark.asyncio
async def test_twilio_sms_success() -> None:
    with patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=_resp({"sid": "SMtest123"}))
    ):
        provider = TwilioOtpProvider(_settings())
        result = await provider.send_otp("+250788123456", "508312", "sms")
    assert result.ok is True
    assert result.provider_ref == "SMtest123"


@pytest.mark.asyncio
async def test_twilio_voice_success() -> None:
    with patch(
        "httpx.AsyncClient.post", new=AsyncMock(return_value=_resp({"sid": "CAtest123"}))
    ):
        provider = TwilioOtpProvider(_settings())
        result = await provider.send_otp("+250788123456", "508312", "voice")
    assert result.ok is True


@pytest.mark.asyncio
async def test_fallback_falls_through_on_unsupported_channel() -> None:
    """Africa's Talking declines voice (ok=False, no exception) -> Twilio handles it."""

    class DecliningProvider:
        async def send_otp(self, phone_e164, code, channel):
            return OtpSendResult(ok=False, error="not supported")

    class WorkingProvider:
        async def send_otp(self, phone_e164, code, channel):
            return OtpSendResult(ok=True, provider_ref="worked")

    chain = FallbackOtpProvider(
        [("declining", DecliningProvider()), ("working", WorkingProvider())]
    )
    result = await chain.send_otp("+250788123456", "508312", "voice")
    assert result.ok is True
    assert result.provider_ref == "worked"


@pytest.mark.asyncio
async def test_fallback_all_fail_returns_last_error() -> None:
    class AlwaysFails:
        async def send_otp(self, phone_e164, code, channel):
            raise RuntimeError("network down")

    chain = FallbackOtpProvider([("a", AlwaysFails()), ("b", AlwaysFails())])
    result = await chain.send_otp("+250788123456", "508312", "sms")
    assert result.ok is False
    assert "network down" in (result.error or "")
