"""Redis sliding-window rate limiter for public buyer endpoints.

Pure ASGI for the same reason as RequestIdMiddleware: no per-request response
relay, so streaming responses pass straight through.
"""

from __future__ import annotations

import time

from fastapi.responses import JSONResponse
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

# Paths that accept unauthenticated traffic and need IP throttling.
LIMITED_PREFIXES = (
    "/v1/buyer/checkout-sessions",
    "/v1/buyer/notify-restock",
)


class RateLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        limit: int = 60,
        window_seconds: int = 60,
    ) -> None:
        self.app = app
        self._limit = limit
        self._window = window_seconds

    def _should_limit(self, path: str, method: str) -> bool:
        if method == "OPTIONS":
            return False
        return any(path.startswith(p) for p in LIMITED_PREFIXES)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._should_limit(
            scope.get("path", ""), scope.get("method", "")
        ):
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        redis = getattr(request.app.state, "redis", None)
        if redis is None:
            await self.app(scope, receive, send)
            return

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
            await self.app(scope, receive, send)
            return

        if count > self._limit:
            response = JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "error": "rate_limited",
                    "retryAfterSeconds": self._window,
                },
                headers={"Retry-After": str(self._window)},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
