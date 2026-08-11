"""Twilio — secondary OTP channel, and the only one of the two that
supports voice cleanly without a hosted callback.

Deliberately uses Twilio's base Messages/Calls APIs, not Twilio Verify:
Verify owns the whole challenge/response lifecycle on Twilio's side (its
own code generation, its own attempt/lockout state), which would duplicate
and conflict with app.otp.service.OtpService already owning that lifecycle
server-side against the exact frontend rate-limit constants. This adapter
is a pure "deliver this code we already generated" client, matching the
OtpProvider Protocol exactly — same contract as the Africa's Talking
adapter and the fake.

Twilio's Calls API accepts inline TwiML via the `Twiml` parameter, so voice
delivery works without standing up a separate webhook endpoint.
"""

from __future__ import annotations

from typing import Literal

import httpx

from app.core.settings import Settings
from app.otp.interfaces import OtpSendResult

_BASE_URL = "https://api.twilio.com/2010-04-01"


def _spelled_out(code: str) -> str:
    return ", ".join(code)


class TwilioOtpProvider:
    def __init__(self, settings: Settings) -> None:
        self._account_sid = settings.twilio_account_sid
        self._auth_token = settings.twilio_auth_token
        self._from_number = settings.twilio_from_number
        self._timeout = settings.ai_provider_timeout_seconds

    async def send_otp(
        self, phone_e164: str, code: str, channel: Literal["sms", "voice"]
    ) -> OtpSendResult:
        if not self._account_sid or not self._auth_token or not self._from_number:
            return OtpSendResult(ok=False, error="Twilio credentials not configured")

        base = f"{_BASE_URL}/Accounts/{self._account_sid}"
        auth = (self._account_sid, self._auth_token)

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            if channel == "sms":
                resp = await client.post(
                    f"{base}/Messages.json",
                    auth=auth,
                    data={
                        "To": phone_e164,
                        "From": self._from_number,
                        "Body": (
                            f"Your SolAI verification code is {code}. "
                            "It expires in 15 minutes."
                        ),
                    },
                )
            else:
                spoken = _spelled_out(code)
                twiml = (
                    "<Response><Say>Your SolAI verification code is: "
                    f"{spoken}. Again, your code is: {spoken}.</Say></Response>"
                )
                resp = await client.post(
                    f"{base}/Calls.json",
                    auth=auth,
                    data={"To": phone_e164, "From": self._from_number, "Twiml": twiml},
                )

            if resp.status_code >= 400:
                try:
                    error = resp.json().get("message", resp.text)
                except ValueError:
                    error = resp.text
                return OtpSendResult(ok=False, error=error)

            body = resp.json()
        return OtpSendResult(ok=True, provider_ref=str(body.get("sid", "")))


__all__ = ["TwilioOtpProvider"]
