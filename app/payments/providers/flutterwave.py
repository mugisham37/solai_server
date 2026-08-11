"""Flutterwave — fills pawaPay's gap: bank transfer, card, second Airtel route.

Used here for bank-destination name enquiry (real account-holder-name
resolution via /v3/accounts/resolve, Nigeria/Ghana-confirmed; coverage for
Rwanda/East Africa bank rails should be verified against current
Flutterwave docs before relying on it in production) and webhook
verification via the documented verif-hash shared-secret header — a
simple, well-documented mechanism, unlike pawaPay's cryptographic
signature scheme.
"""

from __future__ import annotations

import json

import httpx

from app.core.security import constant_time_equals
from app.core.settings import Settings
from app.payments.types import ProviderEvent
from app.schemas.payout import HolderInfo, NameEnquiryInput


class FlutterwaveProvider:
    def __init__(self, settings: Settings) -> None:
        self._secret_key = settings.flutterwave_secret_key
        self._base_url = settings.flutterwave_base_url.rstrip("/")
        self._webhook_secret_hash = settings.flutterwave_webhook_secret_hash
        self._timeout = settings.ai_provider_timeout_seconds

    async def name_enquiry(self, destination: NameEnquiryInput) -> HolderInfo:
        if destination.destinationKind != "bank":
            raise RuntimeError(
                "Flutterwave adapter only resolves bank destinations here — "
                "route mobile-money enquiries to pawaPay"
            )
        if not self._secret_key:
            raise RuntimeError("flutterwave_secret_key is not configured")
        if not destination.bankId or not destination.accountNumber:
            raise RuntimeError("bankId and accountNumber are required for bank name enquiry")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/accounts/resolve",
                headers={"Authorization": f"Bearer {self._secret_key}"},
                json={
                    "account_number": destination.accountNumber,
                    "account_bank": destination.bankId,
                },
            )
            resp.raise_for_status()
            body = resp.json()

        if body.get("status") != "success":
            raise RuntimeError(body.get("message", "Flutterwave account resolution failed"))

        data = body["data"]
        account_number = str(data.get("account_number", destination.accountNumber))
        masked = f"****{account_number[-4:]}" if len(account_number) >= 4 else account_number
        return HolderInfo(
            holderName=data["account_name"],
            maskedDestination=masked,
            railLabel="Bank transfer",
        )

    def verify_webhook_signature(self, headers: dict[str, str]) -> bool:
        if not self._webhook_secret_hash:
            return False
        received = headers.get("verif-hash", "")
        return bool(received) and constant_time_equals(received, self._webhook_secret_hash)

    async def handle_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        if not self.verify_webhook_signature(headers):
            raise PermissionError("invalid Flutterwave webhook signature (verif-hash)")

        data = json.loads(payload.decode("utf-8"))
        event = str(data.get("event", ""))
        status = str(data.get("data", {}).get("status", "")).lower()
        if "charge" in event:
            kind = "collection.succeeded" if status == "successful" else "collection.failed"
        else:
            kind = "disbursement.succeeded" if status == "successful" else "disbursement.failed"

        inner = data.get("data", {})
        return ProviderEvent(
            kind=kind,  # type: ignore[arg-type]
            providerRef=str(inner.get("tx_ref") or inner.get("id") or ""),
            amountMinor=int(float(inner["amount"]) * 100) if inner.get("amount") else None,
            currency=inner.get("currency"),
            raw=data,
        )


__all__ = ["FlutterwaveProvider"]
