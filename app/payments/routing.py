"""(country_code, rail) -> provider routing, per build prompt §7.

name-enquiry and webhook verification were already live-capable.
initiate_collection / get_collection_status now route to the real
PawaPayProvider (MTN/Airtel MoMo — the actual buyer-checkout critical
path) when payment_provider_mode="live"; initiate_disbursement routes
there too for consistency, but PawaPayProvider's own implementation
currently always raises (see its module docstring — the stored payout
destination doesn't carry a real phone number yet, and nothing calls this
method today regardless). payment_provider_mode stays "fake" by default
everywhere in this round — see SOLAI_INTEGRATION_BUILD_PROMPT.md §7.2 —
so none of this activates until the project owner both flips that setting
and supplies real pawaPay credentials.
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
        self._fake = FakePaymentProvider(webhook_secret=settings.payment_webhook_secret)
        self._live = settings.payment_provider_mode == "live"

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
        provider = self._pawapay if self._live else self._fake
        name = "pawapay" if self._live else "fake"
        t = timed()
        try:
            with t:
                result = await provider.initiate_collection(
                    session_id=session_id, amount_minor=amount_minor, currency=currency,
                    phone=phone, rail=rail,
                )
        except Exception:
            observe_provider(name, "payout.collect", "error", t.elapsed)
            raise
        observe_provider(name, "payout.collect", "ok", t.elapsed)
        return result

    async def get_collection_status(self, provider_ref: str) -> CollectionStatusResult:
        provider = self._pawapay if self._live else self._fake
        return await provider.get_collection_status(provider_ref)

    async def initiate_disbursement(
        self, *, payout_id: str, amount_minor: int, currency: str,
        destination: StoredPayoutDestination,
    ) -> DisbursementResult:
        provider = self._pawapay if self._live and destination.rail != "bank" else self._fake
        return await provider.initiate_disbursement(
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
