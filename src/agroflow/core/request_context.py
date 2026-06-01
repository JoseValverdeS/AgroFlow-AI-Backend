"""Contexto por-request via contextvars.

Sirve para que componentes profundos (services, helpers) puedan leer:
- request_id : id correlacionable
- client_ip  : IP del cliente HTTP
- user_agent : header User-Agent
- user_id    : usuario autenticado (lo setea get_current_user dep)
- org_id     : org del usuario autenticado

Sin tener que pasar Request por toda la cadena.

NO usar para hardening de seguridad: estos valores son informativos. Las
validaciones de identidad siguen haciendose con CurrentUser.

En contextos NO-HTTP (jobs scheduler, subscriber MQTT) el contexto queda
en sus defaults (None). Los servicios que auditan ese tipo de evento
usan actor_type='device' o 'system'.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestContext:
    request_id: str | None = None
    client_ip: str | None = None
    user_agent: str | None = None
    user_id: uuid.UUID | None = None
    org_id: uuid.UUID | None = None


# B039: ContextVar con default None y factory para evitar compartir el
# mismo dict mutable entre requests / tareas.
_ctx_var: ContextVar[RequestContext | None] = ContextVar(
    "agroflow_request_ctx", default=None
)


def get_request_context() -> RequestContext:
    return _ctx_var.get()


def set_request_context(ctx: RequestContext) -> object:
    """Setea el ctx para la coroutine actual. Devuelve el token para reset()."""
    return _ctx_var.set(ctx)


def reset_request_context(token: object) -> None:
    _ctx_var.reset(token)  # type: ignore[arg-type]


def update_user_in_context(*, user_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """Despues del auth dep, enriquecemos el ctx con user/org."""
    current = _ctx_var.get()
    _ctx_var.set(
        RequestContext(
            request_id=current.request_id,
            client_ip=current.client_ip,
            user_agent=current.user_agent,
            user_id=user_id,
            org_id=org_id,
        )
    )


__all__ = [
    "RequestContext",
    "get_request_context",
    "reset_request_context",
    "set_request_context",
    "update_user_in_context",
]
