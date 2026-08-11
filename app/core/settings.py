from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_debug: bool = False
    app_secret_key: str = Field(min_length=16)
    api_cors_origins: str = "http://localhost:3000"

    database_url: str = "postgresql+asyncpg://solai:solai@localhost:5432/solai"
    redis_url: str = "redis://localhost:6379/0"

    draft_cookie_name: str = "solai_draft_token"
    draft_cookie_max_age_seconds: int = 60 * 60 * 24 * 30
    draft_max_images: int = 5
    draft_max_upload_bytes: int = 12 * 1024 * 1024

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key_id: str = "solai"
    s3_secret_access_key: str = "solai_secret"
    s3_bucket: str = "solai-drafts"
    s3_public_base_url: str = "http://localhost:9000/solai-drafts"
    s3_region: str = "auto"
    s3_force_path_style: bool = True

    generation_allowance_per_day: int = 5
    generation_inline: bool = True
    ai_provider_mode: str = "fake"

    checkout_session_ttl_ms: int = 30 * 60 * 1000
    momo_timeout_seconds: int = 119
    payment_webhook_secret: str = "fake-webhook-secret"
    payment_provider_mode: str = "fake"

    buyer_rate_limit_per_minute: int = 60
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.1
    otel_exporter_otlp_endpoint: str = ""
    metrics_enabled: bool = True

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
