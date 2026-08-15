"""Prometheus request counters/latency as pure ASGI middleware.

Latency is measured to the *last* body chunk, so a long-lived SSE stream is
recorded once it ends rather than when its headers were sent.
"""

from __future__ import annotations

import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.metrics import REQUEST_COUNT, REQUEST_LATENCY


def low_cardinality_path(path: str) -> str:
    parts = [p for p in path.split("/") if p][:3]
    return "/" + "/".join(parts) if parts else "/"


class MetricsMiddleware:
    def __init__(self, app: ASGIApp, *, enabled: bool = True) -> None:
        self.app = app
        self._enabled = enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not self._enabled or path == "/metrics":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        label_path = low_cardinality_path(path)
        start = time.perf_counter()
        status = 500
        recorded = False

        def record() -> None:
            nonlocal recorded
            if recorded:
                return
            recorded = True
            REQUEST_LATENCY.labels(method=method, path=label_path).observe(
                time.perf_counter() - start
            )
            REQUEST_COUNT.labels(method=method, path=label_path, status=str(status)).inc()

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                record()

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            record()
