"""Redis sliding-window rate limiter for public buyer endpoints."""

from __future__ import annotations

import time
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

# Paths that accept unauthenticated traffic and need IP throttling.
LIMITED_PREFIXES = (
    "/v1/buyer/checkout-sessions",
    "/v1/buyer/notify-restock",
)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: ASGIApp,
        *,
        limit: int = 60,
        window_seconds: int = 60,
    ) -> None:
        super().__init__(app)
        self._limit = limit
        self._window = window_seconds

    def _should_limit(self, path: str, method: str) -> bool:
        if method == "OPTIONS":
            return False
        return any(path.startswith(p) for p in LIMITED_PREFIXES)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not self._should_limit(request.url.path, request.method):
            return await call_next(request)

        redis = getattr(request.app.state, "redis", None)
        if redis is None:
            return await call_next(request)

        client = request.client.host if request.client else "unknown"
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        ip = forwarded or client
        bucket = int(time.time()) // self._window
        key = f"rl:buyer:{ip}:{bucket}"
        try:
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, self._window + 1)
        except Exception:  # noqa: BLE001 — fail open if Redis blips
            return await call_next(request)

        if count > self._limit:
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "error": "rate_limited",
                    "retryAfterSeconds": self._window,
                },
                headers={"Retry-After": str(self._window)},
            )
        return await call_next(request)
