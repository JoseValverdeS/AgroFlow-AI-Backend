"""Configuración de logging estructurado (JSON Lines) con `structlog`.

- En `local`/`test`: salida humana (consola con colores) para legibilidad.
- En `staging`/`prod`: JSON Lines — un objeto por línea, listo para
  ingestar en Loki/CloudWatch/Datadog.
- Cada log lleva: `timestamp`, `level`, `event`, `logger`, y los keywords
  añadidos por contexto (`request_id`, `user_id`, etc.).

Uso:

    from agroflow.core.logging import get_logger
    log = get_logger(__name__)
    log.info("user_logged_in", user_id=user.id, email=user.email)

`get_logger` siempre devuelve un `BoundLogger` listo para usar.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

from agroflow.config import settings


def configure_logging() -> None:
    """Configura structlog y el logging stdlib. Idempotente.

    Llamar una vez al arrancar la app (`main.lifespan`).
    """
    log_level = logging.getLevelName(settings.app_log_level)

    # ----- stdlib logging básico (uvicorn, sqlalchemy, etc. usan stdlib) ----
    logging.basicConfig(
        level=log_level,
        format="%(message)s",
        stream=sys.stdout,
    )

    # ----- Cadena de procesadores compartida ---------------------------------
    timestamper = structlog.processors.TimeStamper(fmt="iso", utc=True)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.stdlib.add_logger_name,
        timestamper,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if settings.app_env in ("local", "test"):
        renderer: Any = structlog.dev.ConsoleRenderer(colors=settings.app_env == "local")
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[
            *shared_processors,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        # Usamos LoggerFactory (stdlib) en vez de PrintLoggerFactory porque
        # add_logger_name necesita un logger con atributo .name. stdlib.Logger
        # lo tiene; PrintLogger no. Como ya hicimos basicConfig de stdlib
        # arriba, los mensajes salen igual por stdout.
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Devuelve un logger structlog con el nombre dado.

    Si no se pasa name, usa el modulo desde donde se llama.
    """
    return structlog.get_logger(name)  # type: ignore[no-any-return]


__all__ = ["configure_logging", "get_logger"]
