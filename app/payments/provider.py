"""Shared payment provider instance, mode-gated by payment_provider_mode.

"live" wires real pawaPay/Flutterwave name-enquiry + webhook verification
(app.payments.routing.RoutingPaymentProvider) while collections/
disbursements stay on the in-memory fake — see that module's docstring for
why. "fake" (default) is the plain in-memory provider, unchanged.
"""

from __future__ import annotations

from functools import lru_cache

from app.core.settings import get_settings
from app.payments.fake import FakePaymentProvider
from app.payments.routing import RoutingPaymentProvider


@lru_cache
def get_payment_provider() -> FakePaymentProvider | RoutingPaymentProvider:
    settings = get_settings()
    if settings.payment_provider_mode == "live":
        return RoutingPaymentProvider(settings)
    secret = getattr(settings, "payment_webhook_secret", None) or "fake-webhook-secret"
    return FakePaymentProvider(webhook_secret=secret)
