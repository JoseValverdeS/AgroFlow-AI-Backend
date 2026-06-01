"""Middleware que inyecta headers de seguridad en cada response.

Headers anadidos (todos overridables si ya vienen en la response):
- X-Content-Type-Options: nosniff
- X-Frame-Options: DENY
- Referrer-Policy: strict-origin-when-cross-origin
- Permissions-Policy: geolocation=(), camera=(), microphone=()
- Strict-Transport-Security: max-age=63072000; includeSubDomains  (solo si TLS terminado upstream)

NO ponemos Content-Security-Policy aqui porque la API no sirve HTML.
"""

from __future__ import annotations

from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_HEADERS: Final[dict[bytes, bytes]] = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"permissions-policy": b"geolocation=(), camera=(), microphone=()",
    b"strict-transport-security": b"max-age=63072000; includeSubDomains",
}


class SecurityHeadersMiddleware:
    """ASGI middleware que agrega security headers a TODAS las responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower(): True for k, _ in headers}
                for hk, hv in _HEADERS.items():
                    if hk not in existing:
                        headers.append((hk, hv))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapped)


__all__ = ["SecurityHeadersMiddleware"]
