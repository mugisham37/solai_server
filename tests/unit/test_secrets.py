"""Unit tests for startup secrets validation."""

from __future__ import annotations

import pytest

from app.core.secrets import validate_secrets
from app.core.settings import Settings


def _settings(**overrides) -> Settings:
    defaults = {
        "app_secret_key": "a-genuinely-long-random-secret-key-value",
        "payment_webhook_secret": "a-real-webhook-secret",
        "s3_secret_access_key": "a-real-s3-secret",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_dev_defaults_pass_in_non_production() -> None:
    validate_secrets(_settings(app_secret_key="dev-secret-key!!"))  # no raise


def test_insecure_default_raises_in_production() -> None:
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        validate_secrets(_settings(app_env="production", app_secret_key="dev-secret-key!!"))


def test_ai_live_mode_without_key_raises_in_production() -> None:
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        validate_secrets(_settings(app_env="production", ai_provider_mode="live"))


def test_ai_live_mode_with_key_passes_in_production() -> None:
    validate_secrets(
        _settings(app_env="production", ai_provider_mode="live", gemini_api_key="real-key")
    )


def test_otp_live_mode_without_provider_raises_in_production() -> None:
    with pytest.raises(RuntimeError, match="AFRICAS_TALKING|TWILIO"):
        validate_secrets(_settings(app_env="production", otp_provider_mode="live"))


def test_otp_live_mode_with_twilio_only_passes_in_production() -> None:
    validate_secrets(
        _settings(
            app_env="production",
            otp_provider_mode="live",
            twilio_account_sid="AC123",
            twilio_auth_token="tok",
        )
    )


def test_payment_live_mode_without_provider_raises_in_production() -> None:
    with pytest.raises(RuntimeError, match="PAWAPAY|FLUTTERWAVE"):
        validate_secrets(_settings(app_env="production", payment_provider_mode="live"))


def test_payment_live_mode_with_pawapay_only_passes_in_production() -> None:
    validate_secrets(
        _settings(
            app_env="production", payment_provider_mode="live", pawapay_api_token="tok"
        )
    )


def test_live_modes_without_credentials_only_warn_outside_production() -> None:
    validate_secrets(
        _settings(app_env="staging", ai_provider_mode="live", otp_provider_mode="live")
    )  # no raise — logs a warning instead
