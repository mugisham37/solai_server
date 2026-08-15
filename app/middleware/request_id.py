"""Request-id middleware — correlates structured logs per HTTP request.

Pure ASGI rather than `BaseHTTPMiddleware`: the latter relays every response
through an anyio memory object stream, which adds a task group per request and,
on the SSE generation endpoint, can stall the response before the first event
reaches the client.
"""

from __future__ import annotations

import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp, header_name: str = "X-Request-Id") -> None:
        self.app = app
        self._header = header_name

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = None
        for raw_key, raw_value in scope.get("headers", []):
            if raw_key.decode("latin-1").lower() == self._header.lower():
                incoming = raw_value.decode("latin-1")
                break
        request_id = incoming or uuid.uuid4().hex

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[self._header] = request_id
            await send(message)

        await self.app(scope, receive, send_with_request_id)
