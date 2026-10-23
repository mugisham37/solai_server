from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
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

    # A single inline generation holds a session for its whole run, so the pool
    # has to cover concurrent generations plus ordinary requests, not just
    # request concurrency. Waiting on a connection is better than failing, but
    # not for long: a request that has queued 10s is already a lost seller.
    db_pool_size: int = 20
    db_max_overflow: int = 20
    db_pool_timeout_seconds: float = 10.0
    db_pool_recycle_seconds: int = 1800
    # Echoing every statement is far too loud (and slow) to leave on with
    # APP_DEBUG, which is on by default locally; opt in explicitly instead.
    db_echo: bool = False

    draft_cookie_name: str = "solai_draft_token"
    # assumed default — confirm before public launch (§10: anonymous draft
    # retention). Cleanup of drafts past this age that never became a shop
    # runs nightly via app/workers/cleanup.py's Arq cron job.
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

    # assumed default — confirm before public launch (§10: generation allowance)
    generation_allowance_per_day: int = 5
    generation_inline: bool = True
    # Every generation event is appended to a Redis list so a reconnecting
    # client can replay what it missed. Outlives a single generation by enough
    # to cover a seller reopening the tab, not longer.
    generation_event_log_ttl_seconds: int = 3600
    # A stream with no new event for this long ends with an error event rather
    # than keeping a connection (and the seller's spinner) alive forever.
    generation_stream_idle_timeout_seconds: float = 120.0
    ai_provider_mode: str = "fake"
    ai_provider_timeout_seconds: float = 45.0
    ai_provider_max_retries: int = 1

    # Gemini — vision extraction (primary) + scene image generation (primary).
    # Model IDs move fast; re-verify current GA names before deploy (see Gemini
    # release notes) rather than trusting these defaults blindly.
    #
    # Currency check 2026-08-15 (Phase 4 of SOLAI_INTEGRATION_BUILD_PROMPT.md):
    # gemini-3.5-flash was one generation behind — gemini-3.7-flash reached GA
    # 2026-08-13, still priced within the original ~$0.20-0.30/generation-run
    # budget ($0.75/$3.75 per M tokens through end of 2026). gemini-3.1-flash-
    # image-preview transitioned preview -> GA under the plain (no "-preview")
    # name in mid-2026 — same model, just the correct non-preview id; not a
    # capability change. Re-verify both again before the actual live-mode
    # flip, not just at this prep stage — this space moves in weeks.
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com"
    gemini_vision_model: str = "gemini-3.7-flash"
    gemini_image_model: str = "gemini-3.1-flash-image"
    # Embedding models are versioned checkpoints, not swapped opportunistically
    # like a chat model — bumping this invalidates every existing pgvector
    # price-comparison embedding, so it needs a deliberate re-embed migration,
    # not a currency-check bump. Left as-is this round.
    gemini_embedding_model: str = "gemini-embedding-001"

    # OpenAI — vision extraction fallback + copywriting/price-explanation
    # fallback + general moderation (omni-moderation).
    #
    # Currency check 2026-08-15: gpt-5.5 was superseded by the GPT-5.6 family
    # (three durable capability tiers — sol/terra/luna — not one model; the
    # bare "gpt-5.6" alias silently routes to sol, the flagship, so it must
    # not be used here). This setting only ever backs a *fallback* path
    # (Gemini/Claude are primary for every capability that uses it), so
    # terra — "competitive with predecessor GPT-5.5 while being half the
    # cost" per OpenAI's own positioning — is the closest match to gpt-5.5's
    # original role, not sol (unnecessary cost for a fallback) or luna
    # (risks structured-output reliability on vision extraction specifically).
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_vision_model: str = "gpt-5.6-terra"
    openai_moderation_model: str = "omni-moderation-latest"

    # Anthropic — English copywriting (primary) + price-explanation phrasing.
    # Currency check 2026-08-15: Claude Opus 5 is now the newer flagship
    # (2026-07-24), but claude-sonnet-5 is still current/GA, not deprecated,
    # and remains the better fit for a repeated, per-listing copywriting call
    # — cost-predictable at high volume, and this task doesn't need Opus-tier
    # reasoning. No change from the prior round's finding.
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    anthropic_model: str = "claude-sonnet-5"

    # Flux Kontext (Black Forest Labs) — scene generation fallback, different
    # vendor from Gemini deliberately, for infra diversity on the core loop.
    # Currency check 2026-08-15: not deprecated — Black Forest Labs' newer
    # FLUX.2 unified create+edit line is now the *flagship* recommendation
    # for image editing, but flux-kontext-pro remains actively available and
    # positioned as a solid, faster option for exactly this use case
    # (straightforward instruction-driven edits of one source photo).
    # Evaluating FLUX.2's edit mode is a real follow-up — different API
    # shape and pricing structure to verify, not a same-day model-id swap —
    # not done as part of this currency check.
    flux_api_key: str = ""
    flux_base_url: str = "https://api.bfl.ai/v1"
    flux_model: str = "flux-kontext-pro"

    # Kinyarwanda MT — never a general chat LLM. Digital Umuganda is
    # distributed as open-weight Hugging Face models, not a hosted API;
    # digital_umuganda_endpoint must point at a self-hosted or HF Inference
    # Endpoint deployment. Left blank by default — the translator chain
    # falls through to Google Translate when it isn't configured.
    digital_umuganda_endpoint: str = ""
    digital_umuganda_api_key: str = ""
    google_translate_api_key: str = ""
    google_translate_base_url: str = "https://translation.googleapis.com/language/translate/v2"

    checkout_session_ttl_ms: int = 30 * 60 * 1000
    # assumed default — confirm before public launch (§10: buyer soft-reserve
    # duration). No cooldown on cancel — a released reservation is
    # immediately re-checkoutable, by design.
    momo_timeout_seconds: int = 119
    payment_webhook_secret: str = "fake-webhook-secret"
    payment_provider_mode: str = "fake"

    # pawaPay — mobile-money specialist, primary for MTN/Airtel across
    # RW/UG/KE/TZ under one account (build prompt §7). Separate sandbox vs
    # production tokens/base URLs — never share credentials across envs.
    pawapay_api_token: str = ""
    pawapay_base_url: str = "https://api.sandbox.pawapay.io"

    # Flutterwave — fills pawaPay's gap (bank transfer, card, a second
    # Airtel route). Used here for bank-destination name enquiry
    # (/v3/accounts/resolve) and webhook verification (verif-hash header).
    flutterwave_secret_key: str = ""
    flutterwave_base_url: str = "https://api.flutterwave.com/v3"
    flutterwave_webhook_secret_hash: str = ""

    # OTP/SMS delivery — Africa's Talking primary (direct local operator
    # interconnects across RW/UG/KE/TZ), Twilio secondary (also handles
    # voice without a hosted callback). OtpService's Redis-backed
    # rate-limit/lockout logic is unaffected by this — only the delivery
    # provider changes.
    otp_provider_mode: str = "fake"
    africas_talking_username: str = ""
    africas_talking_api_key: str = ""
    africas_talking_sender_id: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""

    buyer_rate_limit_per_minute: int = 60
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.1
    otel_exporter_otlp_endpoint: str = ""
    metrics_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _use_asyncpg_driver(cls, v: str) -> str:
        # Managed Postgres (Render, Heroku, ...) hands out plain postgres:// or
        # postgresql:// URLs; the async engine needs the asyncpg driver named.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix) :]
        return v

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
