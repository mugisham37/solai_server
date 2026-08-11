"""(country_code, rail) -> provider routing, per build prompt §7.

Scope for this build round: name-enquiry and webhook verification go live;
collections/disbursements (buyer checkout's MoMo prompt, seller payout
disbursement) deliberately stay on the in-memory fake and are a documented
follow-up round, not silently broken. This means flipping
payment_provider_mode="live" is safe everywhere it's wired (payout
name-enquiry goes genuinely live; buyer checkout keeps working exactly as
before) rather than half-activating a payment path that isn't fully built.
"""

from __future__ import annotations

from app.core.metrics import observe_provider, timed
from app.core.settings import Settings
from app.payments.fake import FakePaymentProvider
from app.payments.providers.flutterwave import FlutterwaveProvider
from app.payments.providers.pawapay import PawaPayProvider
from app.payments.types import (
    CollectionResult,
    CollectionStatusResult,
    DisbursementResult,
    ProviderEvent,
)
from app.schemas.payout import HolderInfo, NameEnquiryInput, StoredPayoutDestination


class RoutingPaymentProvider:
    def __init__(self, settings: Settings) -> None:
        self._pawapay = PawaPayProvider(settings)
        self._flutterwave = FlutterwaveProvider(settings)
        # Collections/disbursements: deferred scope, see module docstring.
        self._fake = FakePaymentProvider(webhook_secret=settings.payment_webhook_secret)

    async def name_enquiry(self, destination: NameEnquiryInput) -> HolderInfo:
        name = "flutterwave" if destination.destinationKind == "bank" else "pawapay"
        provider = self._flutterwave if name == "flutterwave" else self._pawapay
        t = timed()
        try:
            with t:
                result = await provider.name_enquiry(destination)
        except Exception:
            observe_provider(name, "payout.name_enquiry", "error", t.elapsed)
            raise
        observe_provider(name, "payout.name_enquiry", "ok", t.elapsed)
        return result

    async def initiate_collection(
        self, *, session_id: str, amount_minor: int, currency: str, phone: str, rail: str
    ) -> CollectionResult:
        return await self._fake.initiate_collection(
            session_id=session_id, amount_minor=amount_minor, currency=currency,
            phone=phone, rail=rail,
        )

    async def get_collection_status(self, provider_ref: str) -> CollectionStatusResult:
        return await self._fake.get_collection_status(provider_ref)

    async def initiate_disbursement(
        self, *, payout_id: str, amount_minor: int, currency: str,
        destination: StoredPayoutDestination,
    ) -> DisbursementResult:
        return await self._fake.initiate_disbursement(
            payout_id=payout_id, amount_minor=amount_minor, currency=currency,
            destination=destination,
        )

    async def handle_webhook(self, payload: bytes, headers: dict) -> ProviderEvent:
        lower_headers = {k.lower(): v for k, v in headers.items()}
        if "verif-hash" in lower_headers:
            return await self._flutterwave.handle_webhook(payload, lower_headers)
        if "content-digest" in lower_headers and "signature" in lower_headers:
            return await self._pawapay.handle_webhook(payload, lower_headers)
        # Local/dev/test signing scheme (also what the fake collection path above signs with).
        return await self._fake.handle_webhook(payload, headers)

    def sign_webhook(self, payload: bytes) -> str:
        """Test/local-dev helper — mirrors the fake provider's own signing."""
        return self._fake.sign_webhook(payload)


__all__ = ["RoutingPaymentProvider"]
