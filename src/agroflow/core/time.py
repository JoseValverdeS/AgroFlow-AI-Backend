"""Utilidades de tiempo.

Toda fecha/hora dentro del backend es timezone-aware en UTC. Convertir a la
TZ de la org se hace en el borde de la API.
"""

from __future__ import annotations

from datetime import UTC, datetime


def utcnow() -> datetime:
    """`datetime` actual con tzinfo=UTC."""
    return datetime.now(UTC)


def to_utc(dt: datetime) -> datetime:
    """Convierte un datetime naive (asumido UTC) o aware a UTC aware."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
