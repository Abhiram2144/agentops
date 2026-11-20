"""ASGI middleware that enforces bearer token auth on the mounted MCP app."""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.core.security import decode_access_token


class MCPBearerAuthMiddleware:
    """Wraps any ASGI app and rejects requests without a valid JWT bearer token."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth: bytes = headers.get(b"authorization", b"")
        token = auth.decode().removeprefix("Bearer ").strip()

        if not token:
            await self._reject(send, 401, "Missing bearer token")
            return

        try:
            decode_access_token(token)
        except ValueError:
            await self._reject(send, 401, "Invalid or expired token")
            return

        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(send: Callable, status: int, detail: str) -> None:
        body = json.dumps({"error": detail}).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body, "more_body": False})
