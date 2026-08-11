"""Startup secrets validation — production must not rely on committed defaults."""

from __future__ import annotations

from app.core.logging import get_logger
from app.core.settings import Settings

logger = get_logger(__name__)

_INSECURE_DEFAULTS = {
    "app_secret_key": {"test-secret-key-16-chars", "change-me-change-me", "dev-secret-key!!"},
    "payment_webhook_secret": {"fake-webhook-secret"},
    "s3_secret_access_key": {"solai_secret"},
}


def validate_secrets(settings: Settings) -> None:
    """In production, refuse known local defaults. Elsewhere, warn."""
    problems: list[str] = []
    if settings.app_secret_key in _INSECURE_DEFAULTS["app_secret_key"]:
        problems.append("APP_SECRET_KEY")
    if settings.payment_webhook_secret in _INSECURE_DEFAULTS["payment_webhook_secret"]:
        problems.append("PAYMENT_WEBHOOK_SECRET")
    if settings.s3_secret_access_key in _INSECURE_DEFAULTS["s3_secret_access_key"]:
        problems.append("S3_SECRET_ACCESS_KEY")

    # A *_provider_mode="live" flag with no credentials behind it is a
    # silent trap: the app boots fine, then every request into that
    # capability fails deep inside a provider adapter (a confusing 500 for
    # a seller mid-generation) instead of at startup where it's obvious.
    if settings.ai_provider_mode == "live" and not settings.gemini_api_key:
        problems.append("GEMINI_API_KEY (required — ai_provider_mode=live primary vision/scenes)")
    if settings.otp_provider_mode == "live" and not (
        (settings.africas_talking_username and settings.africas_talking_api_key)
        or (settings.twilio_account_sid and settings.twilio_auth_token)
    ):
        problems.append(
            "AFRICAS_TALKING_* or TWILIO_* (required — otp_provider_mode=live, "
            "no OTP provider configured)"
        )
    if settings.payment_provider_mode == "live" and not (
        settings.pawapay_api_token or settings.flutterwave_secret_key
    ):
        problems.append(
            "PAWAPAY_API_TOKEN or FLUTTERWAVE_SECRET_KEY (required — "
            "payment_provider_mode=live, no payment provider configured)"
        )

    if not problems:
        return
    msg = f"Insecure/missing secrets for the configured mode: {', '.join(problems)}"
    if settings.is_production:
        raise RuntimeError(
            f"{msg}. Inject credentials from a secrets manager "
            "(e.g. AWS Secrets Manager / Doppler / Vault) — never commit .env for prod."
        )
    logger.warning("insecure_secrets", fields=problems)
