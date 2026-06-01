"""Alembic environment para AgroFlow AI.

Conexión async (asyncpg). El URL se resuelve desde `agroflow.config.settings`
para que coincida con el runtime; nunca se hardcodea en alembic.ini.

Uso:
    alembic upgrade head
    alembic revision --autogenerate -m "..."

Para autogenerate:
    - Importamos `agroflow.models` (re-export de TODOS los modelos) para que
      `Base.metadata` esté completo.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Settings y metadata
from agroflow.config import settings
from agroflow.core.db import Base

# Importar TODOS los modelos para poblar Base.metadata
import agroflow.models  # noqa: F401

# Alembic Config object
config = context.config

# Setear la URL en runtime desde Settings (driver async).
config.set_main_option("sqlalchemy.url", settings.database_url)

# Logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Metadata target para autogenerate
target_metadata = Base.metadata


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
def _include_object(
    obj: Any,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    """Filtra objetos generados internamente por TimescaleDB.

    TimescaleDB crea tablas internas (`_timescaledb_*`) y vistas materializadas
    para continuous aggregates. Las excluimos del autogenerate para que Alembic
    no intente borrarlas.
    """
    if type_ == "schema" and name is not None and name.startswith("_timescaledb"):
        return False
    if type_ == "table" and name is not None:
        if name.startswith("_timescaledb") or name.startswith("_hyper"):
            return False
    return True


# -----------------------------------------------------------------------------
# Modo offline (genera SQL sin conectarse)
# -----------------------------------------------------------------------------
def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=_include_object,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


# -----------------------------------------------------------------------------
# Modo online (async)
# -----------------------------------------------------------------------------
def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=_include_object,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section) or {},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        future=True,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


# -----------------------------------------------------------------------------
# Despacho
# -----------------------------------------------------------------------------
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
