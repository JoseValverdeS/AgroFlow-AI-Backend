"""Middleware HTTP transversal.

- `RequestIDMiddleware`: lee o genera `x-request-id`. Lo deja en
  `request.state.request_id` y lo escribe en la respuesta. El handler de
  errores lo recoge para incluirlo en el cuerpo.
- `AccessLogMiddleware`: log estructurado por request (método, path,
  status, latencia, request_id, user_id si está disponible).

Ambos son ASGI puros (sin `BaseHTTPMiddleware`) — más rápidos y se
componen mejor con el lifespan.
"""

from __future__ import annotations

import time
import uuid
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agroflow.core.logging import get_logger
from agroflow.core.metrics import (
    http_request_duration_seconds,
    http_requests_total,
)
from agroflow.core.request_context import (
    RequestContext,
    reset_request_context,
    set_request_context,
)

log = get_logger(__name__)

REQUEST_ID_HEADER: Final[str] = "x-request-id"
REQUEST_ID_PREFIX: Final[str] = "req_"


def _new_request_id() -> str:
    """Genera `req_<32 hex>`."""
    return f"{REQUEST_ID_PREFIX}{uuid.uuid4().hex}"


def _header_value(headers: list[tuple[bytes, bytes]], name: str) -> str | None:
    target = name.lower().encode("latin-1")
    for k, v in headers:
        if k.lower() == target:
            return v.decode("latin-1")
    return None


class RequestIDMiddleware:
    """ASGI middleware que inyecta `x-request-id` en cada request/response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = list(scope.get("headers", []))
        incoming = _header_value(headers, REQUEST_ID_HEADER)
        request_id = incoming if incoming else _new_request_id()

        # Guardar en scope.state para que los handlers lo encuentren
        scope.setdefault("state", {})
        scope["state"]["request_id"] = request_id

        # Setear el contextvar para que los services lo lean
        client_ip: str | None = None
        client_info = scope.get("client")
        if client_info:
            client_ip = client_info[0]
        forwarded = _header_value(headers, "x-forwarded-for")
        if forwarded:
            client_ip = forwarded.split(",", 1)[0].strip()
        user_agent = _header_value(headers, "user-agent")
        token = set_request_context(
            RequestContext(
                request_id=request_id,
                client_ip=client_ip,
                user_agent=user_agent,
            )
        )

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                msg_headers = list(message.get("headers", []))
                # Reemplazar o añadir
                msg_headers = [
                    (k, v) for k, v in msg_headers if k.lower() != REQUEST_ID_HEADER.encode()
                ]
                msg_headers.append(
                    (REQUEST_ID_HEADER.encode("latin-1"), request_id.encode("latin-1"))
                )
                message["headers"] = msg_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            reset_request_context(token)


class AccessLogMiddleware:
    """ASGI middleware que loguea una entrada estructurada por request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_holder: dict[str, int] = {"status": 0}

        async def send_capturing(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message.get("status", 0))
            await send(message)

        try:
            await self.app(scope, receive, send_capturing)
        finally:
            duration_s = time.perf_counter() - start
            request_id = scope.get("state", {}).get("request_id")
            method = scope.get("method") or "UNKNOWN"
            path = scope.get("path") or "/"
            # Para evitar cardinalidad alta, usamos un "path_template"
            # simplificado: si tiene UUID, lo reemplazamos. Si la lista
            # crece, lo migramos a usar request.scope["route"].path.
            path_template = _simplify_path(path)
            status = status_holder["status"] or 0
            log.info(
                "http_request",
                method=method,
                path=path,
                status=status,
                duration_ms=round(duration_s * 1000, 2),
                request_id=request_id,
            )
            try:
                http_requests_total.labels(
                    method=method,
                    path_template=path_template,
                    status=str(status),
                ).inc()
                http_request_duration_seconds.labels(
                    method=method, path_template=path_template,
                ).observe(duration_s)
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "metric_inc_failed",
                    metric="http_requests_total",
                    path_template=path_template,
                    error=str(exc),
                )


_UUID_RE_STR = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _simplify_path(path: str) -> str:
    """Reemplaza UUIDs y digits-only por placeholders para bajar cardinalidad."""
    import re as _re
    out = _re.sub(_UUID_RE_STR, ":id", path)
    out = _re.sub(r"/\d+(?=/|$)", "/:n", out)
    return out


__all__ = [
    "AccessLogMiddleware",
    "REQUEST_ID_HEADER",
    "RequestIDMiddleware",
]
