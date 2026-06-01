"""Generación de identificadores.

Decisión (TODO §23 del blueprint resuelto): **UUID v7** para todas las PKs.
Razones:
    - Localidad temporal en B-tree → menos fragmentación que v4.
    - Mantiene unicidad cross-instancia y no expone conteos.
    - Compatibles con tipo `UUID` de PostgreSQL.

Generamos en Python con `uuid_utils.uuid7()` y los pasamos como `uuid.UUID`
estándar a SQLAlchemy. No dependemos de extensiones SQL.
"""

from __future__ import annotations

import uuid

import uuid_utils  # type: ignore[import-untyped]


def new_uuid7() -> uuid.UUID:
    """Genera un UUID v7 nuevo, como `uuid.UUID` estándar.

    `uuid_utils.uuid7()` devuelve un objeto compatible con `uuid.UUID` por la
    interfaz `int`/`bytes`, pero lo normalizamos a la clase estándar para que
    SQLAlchemy y Pydantic lo manejen sin sorpresas.
    """
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)
