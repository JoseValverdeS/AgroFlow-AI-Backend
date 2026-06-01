# Migraciones Alembic — AgroFlow AI

Este directorio contiene las migraciones versionadas del esquema de la
base de datos. Cada cambio del modelo (añadir tabla, columna, índice, …)
**debe** ir acompañado de una migración aquí.

## Comandos básicos

Asumiendo que la API y TimescaleDB están en `docker compose`:

```bash
# Aplicar todas las migraciones pendientes
docker compose run --rm api alembic upgrade head

# Ver estado actual
docker compose run --rm api alembic current
docker compose run --rm api alembic history

# Crear migración manual (recomendado para cambios Timescale)
docker compose run --rm api alembic revision -m "add cool feature"

# Crear migración por autogenerate (revisar siempre)
docker compose run --rm api alembic revision --autogenerate -m "tweak schema"

# Bajar una revisión
docker compose run --rm api alembic downgrade -1
```

## Convenciones

- Una migración hace una sola cosa lógica.
- Mensaje en imperativo (`add zones table`, no `added zones table`).
- **Las migraciones que tocan TimescaleDB** (hypertable, políticas,
  continuous aggregates) se escriben **a mano** con `op.execute(...)`.
  Autogenerate no entiende esos comandos.
- Cada migración debe tener `downgrade` funcional cuando sea técnicamente
  posible.

## La migración inicial

`0001_initial_schema.py` crea:
1. La extensión `timescaledb`.
2. Todas las tablas del modelo de datos (§7.1 del blueprint).
3. La hypertable `telemetry_readings` con `chunk_time_interval`.
4. Política de compresión (después de `TSDB_COMPRESSION_AFTER_DAYS`).
5. Política de retención (`TSDB_RETENTION_DAYS`).
6. Continuous aggregate `telemetry_readings_1m` con su refresh policy.
