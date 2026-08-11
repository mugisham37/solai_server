"""Optional OpenTelemetry + Sentry bootstrap (no-op when unset / deps missing)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.logging import get_logger

if TYPE_CHECKING:
    from app.core.settings import Settings

logger = get_logger(__name__)


def configure_observability(settings: Settings) -> None:
    _configure_sentry(settings)
    _configure_otel(settings)


def _configure_sentry(settings: Settings) -> None:
    dsn = getattr(settings, "sentry_dsn", "") or ""
    if not dsn:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
    except ImportError:
        logger.warning("sentry_sdk_missing")
        return
    sentry_sdk.init(
        dsn=dsn,
        environment=settings.app_env,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        integrations=[FastApiIntegration(), SqlalchemyIntegration()],
    )
    logger.info("sentry_configured", env=settings.app_env)


def _configure_otel(settings: Settings) -> None:
    endpoint = getattr(settings, "otel_exporter_otlp_endpoint", "") or ""
    if not endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning("otel_packages_missing")
        return

    resource = Resource.create({"service.name": "solai-server", "deployment.environment": settings.app_env})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
    )
    trace.set_tracer_provider(provider)
    # FastAPIInstrumentor is applied in main after app creation.
    settings._otel_ready = True  # type: ignore[attr-defined]
    logger.info("otel_configured", endpoint=endpoint)


def instrument_fastapi(app: object, settings: Settings) -> None:
    if not getattr(settings, "_otel_ready", False):
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    except ImportError:
        return
    FastAPIInstrumentor.instrument_app(app)  # type: ignore[arg-type]
