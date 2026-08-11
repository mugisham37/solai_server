from typing import Literal, Protocol


class OtpSendResult:
    def __init__(self, *, ok: bool, provider_ref: str | None = None, error: str | None = None) -> None:
        self.ok = ok
        self.provider_ref = provider_ref
        self.error = error


class OtpProvider(Protocol):
    async def send_otp(
        self, phone_e164: str, code: str, channel: Literal["sms", "voice"]
    ) -> OtpSendResult: ...
