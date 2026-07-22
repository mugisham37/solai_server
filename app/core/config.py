from __future__ import annotations

import base64
from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False

    database_url: str = "postgresql+asyncpg://solai:solai@localhost:5432/solai"
    redis_url: str = "redis://localhost:6379/0"

    cors_origins: str = "http://localhost:3000"
    frontend_url: str = "http://localhost:3000"

    jwt_private_key_pem: str = ""
    jwt_public_key_pem: str = ""
    jwt_kid: str = "solai-key-1"
    jwt_previous_public_key_pem: str | None = None
    jwt_previous_kid: str | None = None
    access_token_ttl_minutes: int = 15
    refresh_token_sliding_days: int = 14
    refresh_token_absolute_days: int = 60

    field_encryption_key: str = ""

    email_provider: Literal["console", "smtp", "resend"] = "console"
    sms_provider: Literal["console", "africas_talking"] = "console"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_from_email: str = "noreply@solai.app"
    smtp_from_name: str = "SolAI"
    resend_api_key: str = ""

    africas_talking_api_key: str = ""
    africas_talking_username: str = ""
    africas_talking_sender_id: str = "SolAI"

    refresh_cookie_name: str = "solai_refresh"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_domain: str | None = None
    # Must cover every path that reads the current session from this
    # cookie (sessions list, password change's "revoke all but mine"), not
    # just /auth itself — a browser never attaches a cookie to a request
    # whose path falls outside the cookie's own Path scope.
    refresh_cookie_path: str = "/api/v1"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator("refresh_cookie_samesite", mode="before")
    @classmethod
    def normalize_samesite(cls, value: str) -> str:
        return value.lower()

    @property
    def jwt_private_key_pem_decoded(self) -> str:
        return _decode_pem(self.jwt_private_key_pem)

    @property
    def jwt_public_key_pem_decoded(self) -> str:
        return _decode_pem(self.jwt_public_key_pem)

    @property
    def jwt_previous_public_key_pem_decoded(self) -> str | None:
        if not self.jwt_previous_public_key_pem:
            return None
        return _decode_pem(self.jwt_previous_public_key_pem)


def _decode_pem(value: str) -> str:
    if not value:
        return ""
    if "BEGIN" in value:
        return value
    return base64.b64decode(value).decode()


@lru_cache
def get_settings() -> Settings:
    return Settings()
