"""Shared payment provider instance (fake for local; swap for live later)."""

from __future__ import annotations

from functools import lru_cache

from app.core.settings import get_settings
from app.payments.fake import FakePaymentProvider


@lru_cache
def get_payment_provider() -> FakePaymentProvider:
    settings = get_settings()
    secret = getattr(settings, "payment_webhook_secret", None) or "fake-webhook-secret"
    return FakePaymentProvider(webhook_secret=secret)
