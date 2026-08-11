"""Prometheus metrics — generation stages, providers, webhook lag, Arq depth."""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry()

REQUEST_COUNT = Counter(
    "solai_http_requests_total",
    "HTTP requests",
    ["method", "path", "status"],
    registry=REGISTRY,
)
REQUEST_LATENCY = Histogram(
    "solai_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "path"],
    registry=REGISTRY,
)
GENERATION_STAGE_DURATION = Histogram(
    "solai_generation_stage_duration_seconds",
    "Generation stage duration",
    ["stage"],
    registry=REGISTRY,
)
PROVIDER_CALLS = Counter(
    "solai_provider_calls_total",
    "External provider calls",
    ["provider", "operation", "status"],
    registry=REGISTRY,
)
PROVIDER_LATENCY = Histogram(
    "solai_provider_latency_seconds",
    "External provider latency",
    ["provider", "operation"],
    registry=REGISTRY,
)
WEBHOOK_LAG = Histogram(
    "solai_payment_webhook_lag_seconds",
    "Lag between collection start and webhook handling",
    registry=REGISTRY,
)
ARQ_QUEUE_DEPTH = Gauge(
    "solai_arq_queue_depth",
    "Approximate Arq queue depth",
    registry=REGISTRY,
)


def observe_provider(provider: str, operation: str, status: str, seconds: float) -> None:
    PROVIDER_CALLS.labels(provider=provider, operation=operation, status=status).inc()
    PROVIDER_LATENCY.labels(provider=provider, operation=operation).observe(seconds)


def observe_generation_stage(stage: str, seconds: float) -> None:
    GENERATION_STAGE_DURATION.labels(stage=stage).observe(seconds)


def observe_webhook_lag(seconds: float) -> None:
    WEBHOOK_LAG.observe(max(0.0, seconds))


def set_arq_depth(depth: int) -> None:
    ARQ_QUEUE_DEPTH.set(depth)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


class timed:
    """Context manager that returns elapsed seconds on exit via .elapsed."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self._start = 0.0

    def __enter__(self) -> timed:
        self._start = time.perf_counter()
        return self

    def __exit__(self, *args: Any) -> None:
        self.elapsed = time.perf_counter() - self._start
