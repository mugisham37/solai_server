"""Provider-chain-with-fallback for OTP delivery — same primary/fallback
pattern as app.ai.fallback, adapted for OtpProvider's boolean-result
contract: unlike the AI capability Protocols (which signal failure only via
exceptions), OtpProvider.send_otp can also return ok=False as a normal
result (e.g. Africa's Talking declining voice channel) — that must trigger
fallback too, not just an exception.
"""

from __future__ import annotations

from typing import Literal

from app.core.metrics import observe_provider, timed
from app.otp.interfaces import OtpProvider, OtpSendResult

OtpProviderChain = list[tuple[str, OtpProvider]]


class FallbackOtpProvider:
    def __init__(self, chain: OtpProviderChain) -> None:
        self._chain = chain

    async def send_otp(
        self, phone_e164: str, code: str, channel: Literal["sms", "voice"]
    ) -> OtpSendResult:
        if not self._chain:
            return OtpSendResult(ok=False, error="No OTP providers configured")

        last_error: str | None = None
        operation = f"otp.send.{channel}"
        for name, provider in self._chain:
            t = timed()
            try:
                with t:
                    result = await provider.send_otp(phone_e164, code, channel)
            except Exception as exc:  # noqa: BLE001
                observe_provider(name, operation, "error", t.elapsed)
                last_error = str(exc)
                continue
            if result.ok:
                observe_provider(name, operation, "ok", t.elapsed)
                return result
            observe_provider(name, operation, "error", t.elapsed)
            last_error = result.error

        return OtpSendResult(ok=False, error=last_error or "All OTP providers failed")


__all__ = ["FallbackOtpProvider", "OtpProviderChain"]
