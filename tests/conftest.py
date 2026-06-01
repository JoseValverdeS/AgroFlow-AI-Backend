"""Fixtures compartidas para los tests del backend.

Estrategia:
- DB efimera con SQLite aiosqlite para tests unitarios rapidos.
  La mayoria de las queries son ANSI y SQLAlchemy abstrae las diferencias.
- Para tests que requieren TimescaleDB (telemetria hypertable), usar
  testcontainers-postgres en Fase 3.
- Cada test recibe una AsyncSession aislada (rollback al final).
- Cliente HTTP con httpx.AsyncClient + ASGITransport.

JWT en tests: el JWT_SECRET real del .env no se usa - se inyecta uno
fijo (test-secret-...) via variable de entorno antes del import.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Forzar entorno test ANTES de importar agroflow (carga settings con APP_ENV=test).
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-secret-do-not-use-in-prod-12345678901234567890")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("APP_LOG_LEVEL", "WARNING")

from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB  # noqa: E402
from sqlalchemy.dialects.postgresql import UUID as PG_UUID  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402

# -----------------------------------------------------------------------------
# Compilers para que SQLite acepte tipos PostgreSQL-only.
#
# Esto solo afecta a la compilacion DDL en SQLite - en Postgres real se
# mantiene el tipo nativo. Permite correr la suite sin un contenedor Postgres
# para tests rapidos. Los tests que dependen de TimescaleDB (telemetria) ya
# usaran testcontainers en Fase 3.
# -----------------------------------------------------------------------------


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "JSON"


@compiles(INET, "sqlite")
def _compile_inet_sqlite(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "TEXT"


@compiles(PG_UUID, "sqlite")
def _compile_uuid_sqlite(type_, compiler, **kw):  # noqa: ANN001, ARG001
    return "CHAR(36)"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(type_, compiler, **kw):  # noqa: ANN001, ARG001
    # SQLite no tiene tipo ARRAY. Lo mapeamos a TEXT (serializado como JSON
    # por SQLAlchemy a nivel aplicacion no funcionara automaticamente, pero
    # los tests actuales no insertan datos en columnas ARRAY).
    return "TEXT"


from agroflow import models as _models_registry  # noqa: E402, F401
from agroflow.api.deps import get_db  # noqa: E402
from agroflow.core.db import Base  # noqa: E402
from agroflow.main import create_app  # noqa: E402

# -----------------------------------------------------------------------------
# Fixtures Postgres real (testcontainers). Solo se evaluan si un test las pide.
# -----------------------------------------------------------------------------

@pytest_asyncio.fixture(scope="function")
async def db_engine() -> AsyncIterator[AsyncEngine]:
    """Engine SQLite aiosqlite efimero por test.

    Se crean todas las tablas con Base.metadata.create_all (saltamos
    Alembic en tests rapidos). TimescaleDB-specific (hypertables,
    politicas) NO se aplican aqui - esos tests usaran Postgres real.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        echo=False,
    )

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """AsyncSession con rollback automatico al final del test."""
    factory = async_sessionmaker(bind=db_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        yield session
        await session.rollback()



@pytest_asyncio.fixture(scope="function")
async def client(db_engine: AsyncEngine) -> AsyncIterator[AsyncClient]:
    """Cliente HTTP que sobreescribe get_db para usar el engine del test."""
    factory = async_sessionmaker(bind=db_engine, expire_on_commit=False, autoflush=False)
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """Limpia el rate limiter entre tests para que sean independientes."""
    from agroflow.api.rate_limit import _reset_for_tests
    _reset_for_tests()
