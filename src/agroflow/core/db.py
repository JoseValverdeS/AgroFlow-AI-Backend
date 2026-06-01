"""Capa de acceso a base de datos.

- `Base`: declarative base compartida por todos los módulos.
- `engine`: AsyncEngine global construido a partir de `settings.database_url`.
- `AsyncSessionLocal`: factoría de `AsyncSession`.
- `get_session`: dependency para FastAPI (yield).
- Mixins (`TimestampMixin`, `SoftDeleteMixin`) usados por los modelos.

Convenciones:
    - Todas las PKs son UUID v7 generadas en Python (ver `core.ids`).
    - Todas las fechas son `timestamp with time zone`.
    - Las tablas siguen `snake_case` y se nombran en plural (organizations,
      users, ...).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    declared_attr,
    mapped_column,
)

from agroflow.config import settings
from agroflow.core.ids import new_uuid7
from agroflow.core.time import utcnow

# -----------------------------------------------------------------------------
# Convención de nombres
#
# Le decimos a Alembic cómo nombrar índices, FKs, PKs, etc. para que las
# migraciones autogeneradas sean estables y cross-DB.
# -----------------------------------------------------------------------------
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata_obj = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """Base declarativa compartida por todos los modelos del proyecto."""

    metadata = metadata_obj

    # Nombres de tabla bonitos por defecto: `MyClass` → `my_classs` no es ideal,
    # así que los modelos definen `__tablename__` explícitamente. Esto se queda
    # como red de seguridad.
    @declared_attr.directive
    def __tablename__(cls) -> str:  # noqa: N805
        # CamelCase → snake_case + plural simple (cada modelo lo
        # sobreescribe explícitamente).
        import re

        name = re.sub(r"(?<!^)(?=[A-Z])", "_", cls.__name__).lower()
        return name + ("" if name.endswith("s") else "s")


# -----------------------------------------------------------------------------
# Mixins compartidos
# -----------------------------------------------------------------------------
class TimestampMixin:
    """Añade `created_at` y `updated_at` (timestamptz, UTC).

    `updated_at` se mantiene a nivel ORM (onupdate=utcnow). En operaciones
    SQL en bruto (p.ej. updates desde el subscriber MQTT) hay que setearlo
    explícitamente.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        index=False,
    )


class SoftDeleteMixin:
    """Añade `deleted_at` para soft-delete de entidades de dominio.

    Usado en: organizations, farms, zones, rules (decisión §23 del blueprint).
    Los repositorios deben filtrar por `deleted_at IS NULL` por defecto.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
        default=None,
    )


# -----------------------------------------------------------------------------
# Helper para columnas PK uuid v7
# -----------------------------------------------------------------------------
def uuid_pk() -> Any:
    """`mapped_column` para una PK UUID v7 generada en Python."""
    from sqlalchemy.dialects.postgresql import UUID as PG_UUID

    return mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=new_uuid7,
    )


def uuid_fk(*args: Any, **kwargs: Any) -> Any:
    """Atajo para columnas UUID que serán FK a otra tabla."""
    from sqlalchemy.dialects.postgresql import UUID as PG_UUID

    return mapped_column(PG_UUID(as_uuid=True), *args, **kwargs)


# -----------------------------------------------------------------------------
# Engine y sessionmaker
# -----------------------------------------------------------------------------
def _build_engine() -> AsyncEngine:
    """Crea el AsyncEngine con pool tuning desde settings.

    SQLite (tests) usa StaticPool implicito y NO acepta pool_size /
    max_overflow / pool_recycle / pool_timeout. Postgres usa QueuePool
    y los necesita para performance en produccion.
    """
    kwargs: dict[str, Any] = {
        "echo": settings.db_echo,
        "pool_pre_ping": True,
        "future": True,
    }
    if not settings.database_url.startswith("sqlite"):
        kwargs["pool_size"] = settings.db_pool_size
        kwargs["max_overflow"] = settings.db_max_overflow
        kwargs["pool_timeout"] = settings.db_pool_timeout_s
        kwargs["pool_recycle"] = settings.db_pool_recycle_s
    return create_async_engine(settings.database_url, **kwargs)


engine: AsyncEngine = _build_engine()

AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: cede una `AsyncSession` y la cierra al final.

    Hace commit/rollback automáticos según el resultado del bloque.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


# -----------------------------------------------------------------------------
# Re-exports cómodos para los modelos
# -----------------------------------------------------------------------------
__all__ = [
    "AsyncSessionLocal",
    "Base",
    "SoftDeleteMixin",
    "TimestampMixin",
    "engine",
    "get_session",
    "uuid_fk",
    "uuid_pk",
    "uuid",
]
