"""Fake payment provider — collections, status, webhook signature verify."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from typing import Protocol

from app.core.security import constant_time_equals
from app.payments.types import (
    CollectionResult,
    CollectionStatusResult,
    DisbursementResult,
    ProviderEvent,
)
from app.schemas.payout import HolderInfo, NameEnquiryInput, StoredPayoutDestination


class PaymentProvider(Protocol):
    async def name_enquiry(self, destination: NameEnquiryInput) -> HolderInfo: ...

    async def initiate_collection(
        self,
        *,
        session_id: str,
        amount_minor: int,
        currency: str,
        phone: str,
        rail: str,
    ) -> CollectionResult: ...

    async def get_collection_status(self, provider_ref: str) -> CollectionStatusResult: ...

    async def initiate_disbursement(
        self,
        *,
        payout_id: str,
        amount_minor: int,
        currency: str,
        destination: StoredPayoutDestination,
    ) -> DisbursementResult: ...

    async def handle_webhook(self, payload: bytes, headers: dict) -> ProviderEvent: ...


class FakePaymentProvider:
    """In-memory fake. Collections succeed immediately on confirm/status poll."""

    def __init__(self, *, webhook_secret: str = "fake-webhook-secret") -> None:
        self._webhook_secret = webhook_secret
        self._collections: dict[str, CollectionStatusResult] = {}
        self._collection_meta: dict[str, dict] = {}

    async def name_enquiry(self, destination: NameEnquiryInput) -> HolderInfo:
        if destination.destinationKind == "bank":
            masked = f"****{(destination.accountNumber or '0000')[-4:]}"
            return HolderInfo(
                holderName="U. AMARA",
                maskedDestination=masked,
                railLabel=destination.bankId or "Bank",
            )
        phone = (
            destination.airtelPhoneE164
            or destination.walletPhoneE164
            or destination.phoneE164
        )
        masked = f"+*** *** *{phone[-3:]}" if len(phone) >= 3 else phone
        rail = "Airtel Money" if destination.destinationKind == "airtel" else "MTN MoMo"
        if destination.detectedNetworkId == "airtel":
            rail = "Airtel Money"
        return HolderInfo(
            holderName="U. AMARA",
            maskedDestination=masked,
            railLabel=rail,
        )

    async def initiate_collection(
        self,
        *,
        session_id: str,
        amount_minor: int,
        currency: str,
        phone: str,
        rail: str,
    ) -> CollectionResult:
        digits = "".join(c for c in phone if c.isdigit())
        provider_ref = f"fake_col_{secrets.token_hex(8)}"
        self._collections[provider_ref] = CollectionStatusResult(
            providerRef=provider_ref,
            status="pending",
            amountMinor=amount_minor,
            currency=currency,
        )
        self._collection_meta[provider_ref] = {
            "sessionId": session_id,
            "rail": rail,
        }
        return CollectionResult(
            providerRef=provider_ref,
            status="pending",
            promptPhone=digits,
        )

    async def get_collection_status(self, provider_ref: str) -> CollectionStatusResult:
        row = self._collections.get(provider_ref)
        if row is None:
            return CollectionStatusResult(providerRef=provider_ref, status="failed")
        return row

    async def confirm_collection(self, provider_ref: str) -> CollectionStatusResult:
        """Test/QA helper — mark pending collection succeeded (fake MoMo approve)."""
        row = self._collections.get(provider_ref)
        if row is None:
            return CollectionStatusResult(providerRef=provider_ref, status="failed")
        updated = row.model_copy(update={"status": "succeeded"})
        self._collections[provider_ref] = updated
        return updated

    async def cancel_collection(self, provider_ref: str) -> CollectionStatusResult:
        row = self._collections.get(provider_ref)
        if row is None:
            return CollectionStatusResult(providerRef=provider_ref, status="cancelled")
        updated = row.model_copy(update={"status": "cancelled"})
        self._collections[provider_ref] = updated
        return updated

    async def initiate_disbursement(
        self,
        *,
        payout_id: str,
        amount_minor: int,
        currency: str,
        destination: StoredPayoutDestination,
    ) -> DisbursementResult:
        return DisbursementResult(
            providerRef=f"fake_dis_{payout_id[:12]}",
            status="succeeded",
        )

    def sign_webhook(self, payload: bytes) -> str:
        return hmac.new(
            self._webhook_secret.encode("utf-8"),
            payload,
            hashlib.sha256,
        ).hexdigest()

    async def handle_webhook(self, payload: bytes, headers: dict) -> ProviderEvent:
        sig = (
            headers.get("x-solai-signature")
            or headers.get("X-Solai-Signature")
            or ""
        )
        expected = self.sign_webhook(payload)
        if not sig or not constant_time_equals(sig, expected):
            raise PermissionError("invalid webhook signature")

        data = json.loads(payload.decode("utf-8"))
        kind = data.get("kind", "collection.succeeded")
        provider_ref = str(data.get("providerRef", ""))
        status_map = {
            "collection.succeeded": "succeeded",
            "collection.failed": "failed",
            "collection.cancelled": "cancelled",
        }
        if kind in status_map and provider_ref:
            existing = self._collections.get(provider_ref)
            self._collections[provider_ref] = CollectionStatusResult(
                providerRef=provider_ref,
                status=status_map[kind],  # type: ignore[arg-type]
                amountMinor=data.get("amountMinor", existing.amountMinor if existing else None),
                currency=data.get("currency", existing.currency if existing else None),
            )
        return ProviderEvent(
            kind=kind,
            providerRef=provider_ref,
            amountMinor=data.get("amountMinor"),
            currency=data.get("currency"),
            raw=data,
        )
