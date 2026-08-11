"""Africa's Talking — pan-African SMS aggregator (primary OTP channel).

Direct local operator interconnects across Rwanda/Uganda/Kenya/Tanzania
under one account improves deliverability versus routing through
international SMPP hops. AT has no dedicated OTP/Verify product — this
sends our own pre-generated code (owned and rate-limited by
app.otp.service.OtpService) as a plain transactional SMS via the standard
bulk-messaging endpoint.

Voice delivery is deliberately NOT implemented here: AT's Voice API expects
a publicly-reachable XML callback describing what to say, which is a
separate hosted-endpoint concern outside this client's scope. A "voice"
request raises, so the OtpService's provider chain falls through to Twilio
(app.otp.providers.twilio), which supports inline voice instructions
without a hosted callback.
"""

from __future__ import annotations

from typing import Literal

import httpx

from app.core.settings import Settings
from app.otp.interfaces import OtpSendResult

_LIVE_URL = "https://api.africastalking.com/version1/messaging/bulk"
_SANDBOX_URL = "https://api.sandbox.africastalking.com/version1/messaging"


class AfricasTalkingOtpProvider:
    def __init__(self, settings: Settings) -> None:
        self._username = settings.africas_talking_username
        self._api_key = settings.africas_talking_api_key
        self._sender_id = settings.africas_talking_sender_id
        self._timeout = settings.ai_provider_timeout_seconds
        self._url = _SANDBOX_URL if self._username == "sandbox" else _LIVE_URL

    async def send_otp(
        self, phone_e164: str, code: str, channel: Literal["sms", "voice"]
    ) -> OtpSendResult:
        if channel == "voice":
            return OtpSendResult(
                ok=False, error="Africa's Talking adapter does not support voice OTP"
            )
        if not self._username or not self._api_key:
            return OtpSendResult(ok=False, error="Africa's Talking credentials not configured")

        data = {
            "username": self._username,
            "to": phone_e164,
            "message": f"Your SolAI verification code is {code}. It expires in 15 minutes.",
        }
        if self._sender_id:
            data["from"] = self._sender_id

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                self._url,
                headers={
                    "apiKey": self._api_key,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                data=data,
            )
            resp.raise_for_status()
            body = resp.json()

        recipients = body.get("SMSMessageData", {}).get("Recipients", [])
        if not recipients:
            return OtpSendResult(ok=False, error="No recipients accepted by Africa's Talking")
        recipient = recipients[0]
        status = str(recipient.get("status", "")).lower()
        if status not in {"success", "sent", "queued"}:
            return OtpSendResult(ok=False, error=recipient.get("status", "unknown error"))
        return OtpSendResult(ok=True, provider_ref=str(recipient.get("messageId", "")))


__all__ = ["AfricasTalkingOtpProvider"]
