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

    if not problems:
        return
    msg = f"Insecure default secrets in use: {', '.join(problems)}"
    if settings.is_production:
        raise RuntimeError(
            f"{msg}. Inject credentials from a secrets manager "
            "(e.g. AWS Secrets Manager / Doppler / Vault) — never commit .env for prod."
        )
    logger.warning("insecure_secrets", fields=problems)
