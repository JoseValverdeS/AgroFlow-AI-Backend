"""Acceso a datos para telemetria.

- insert_reading: inserta una fila en telemetry_readings.
- get_sensor_for_topic: resuelve sensor + zone + org desde el topic MQTT.
- history(...): GET con time_bucket en Postgres; raw select en SQLite.
- latest_by_zone: ultima fila por sensor en una zona.

Notar: usamos `insert(...).on_conflict_do_nothing()` para idempotencia ante
re-entregas del broker (la PK es (ts, sensor_id)).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import Device, Sensor, SensorType
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.telemetry.models import TelemetryReading


class TelemetryRepository:

    # ---------------------------------------------------- topic resolution

    async def resolve_sensor(
        self,
        db: AsyncSession,
        *,
        sensor_id: uuid.UUID,
    ) -> tuple[Sensor, Device, Zone | None, SensorType | None] | None:
        """Devuelve (sensor, device, zone?, sensor_type?) si existe; None si no.

        El cuarto elemento es la fila del catalogo `sensor_types` que aplica al
        sensor (por `sensor_type_id` o, fallback, por `sensor_type` string).
        Lo usa el service para validar rangos dinamicos (vs hardcode).
        """
        stmt = (
            select(Sensor, Device, Zone, SensorType)
            .join(Device, Device.id == Sensor.device_id)
            .outerjoin(Zone, Zone.id == Sensor.zone_id)
            .outerjoin(
                SensorType,
                # FK explicito si esta seteado; si no, match por code legacy.
                (SensorType.id == Sensor.sensor_type_id)
                | (
                    (Sensor.sensor_type_id.is_(None))
                    & (SensorType.code == Sensor.sensor_type)
                ),
            )
            .where(Sensor.id == sensor_id)
        )
        row = (await db.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1], row[2], row[3]

    async def get_device_by_id(
        self, db: AsyncSession, *, device_id: uuid.UUID
    ) -> Device | None:
        stmt = select(Device).where(Device.id == device_id)
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_sensors_in_zone(
        self,
        db: AsyncSession,
        *,
        zone_id: uuid.UUID,
        org_id: uuid.UUID,
    ) -> list[Sensor]:
        """Sensores de una zona, filtrados por org (a traves de Farm)."""
        stmt = (
            select(Sensor)
            .join(Zone, Zone.id == Sensor.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Zone.id == zone_id, Farm.org_id == org_id)
        )
        return list((await db.execute(stmt)).scalars().all())

    # ------------------------------------------------------------- inserts

    async def insert_reading(
        self,
        db: AsyncSession,
        *,
        ts: datetime,
        sensor_id: uuid.UUID,
        zone_id: uuid.UUID | None,
        value_num: float | None = None,
        value_json: dict | None = None,
        quality_flag: int = 0,
    ) -> None:
        """Inserta. Idempotente sobre (ts, sensor_id) en Postgres.

        En SQLite no hay ON CONFLICT con la misma sintaxis — caemos a un
        upsert manual (insert + ignore en caso de IntegrityError).
        """
        bind = db.get_bind()
        dialect = bind.dialect.name if bind else "postgresql"
        values = {
            "ts": ts,
            "sensor_id": sensor_id,
            "zone_id": zone_id,
            "value_num": value_num,
            "value_json": value_json,
            "quality_flag": quality_flag,
        }
        if dialect == "postgresql":
            stmt = pg_insert(TelemetryReading).values(**values).on_conflict_do_nothing(
                index_elements=["ts", "sensor_id"]
            )
            await db.execute(stmt)
            return
        # SQLite / otros: insert simple, capturar IntegrityError arriba.
        await db.execute(TelemetryReading.__table__.insert().values(**values))

    # ------------------------------------------------------------ queries

    async def history(
        self,
        db: AsyncSession,
        *,
        sensor_ids: Sequence[uuid.UUID],
        ts_from: datetime,
        ts_to: datetime,
        bucket: str,
    ) -> list[dict[str, Any]]:
        """Devuelve la serie agregada por bucket. `bucket` in raw|1m|5m|1h|1d.

        Para `raw` devuelve filas crudas. Para los buckets, usa time_bucket
        en Postgres (TimescaleDB) y un fallback con date_trunc / strftime en
        SQLite (los tests no necesitan agregaciones reales).
        """
        if not sensor_ids:
            return []
        bind = db.get_bind()
        dialect = bind.dialect.name if bind else "postgresql"

        if bucket == "raw":
            stmt = (
                select(
                    TelemetryReading.ts,
                    TelemetryReading.sensor_id,
                    TelemetryReading.value_num,
                    TelemetryReading.value_json,
                    TelemetryReading.quality_flag,
                )
                .where(
                    TelemetryReading.sensor_id.in_(sensor_ids),
                    TelemetryReading.ts >= ts_from,
                    TelemetryReading.ts < ts_to,
                )
                .order_by(TelemetryReading.ts.asc())
            )
            rows = (await db.execute(stmt)).all()
            return [
                {
                    "ts": r.ts,
                    "sensor_id": r.sensor_id,
                    "value_num": r.value_num,
                    "value_json": r.value_json,
                    "quality_flag": r.quality_flag,
                }
                for r in rows
            ]

        # Buckets agregados
        interval_map = {"1m": "1 minute", "5m": "5 minutes", "1h": "1 hour", "1d": "1 day"}
        if bucket not in interval_map:
            return []
        interval = interval_map[bucket]

        # Continuous aggregates precomputados (migraciones 0001 y 0009).
        # Usar la vista materializada en vez de la raw para buckets fijos
        # acelera 10-100x sobre rangos largos (la raw puede estar comprimida).
        _CAGG_VIEWS: dict[str, str] = {
            "1m": "telemetry_readings_1m",
            "5m": "telemetry_readings_5m",
            "1h": "telemetry_readings_1h",
            "1d": "telemetry_readings_1d",
        }

        if dialect == "postgresql":
            view = _CAGG_VIEWS.get(bucket)
            if view is not None:
                # Lectura directa del continuous aggregate. Las columnas
                # se llaman bucket / avg_value / min_value / max_value / n.
                sql = text(
                    f"""
                    SELECT bucket    AS ts_bucket,
                           sensor_id,
                           avg_value AS avg_v,
                           min_value AS min_v,
                           max_value AS max_v,
                           n
                    FROM {view}
                    WHERE sensor_id = ANY(:sensor_ids)
                      AND bucket >= :ts_from AND bucket < :ts_to
                    ORDER BY bucket
                    """
                )
                result = await db.execute(
                    sql,
                    {
                        "sensor_ids": list(sensor_ids),
                        "ts_from": ts_from,
                        "ts_to": ts_to,
                    },
                )
            else:
                # Fallback: bucket dinamico sobre la raw. Solo deberia caer
                # aqui si alguien agrega un bucket nuevo sin su CAGG.
                sql = text(
                    """
                    SELECT time_bucket(:interval, ts) AS ts_bucket,
                           sensor_id,
                           AVG(value_num) AS avg_v,
                           MIN(value_num) AS min_v,
                           MAX(value_num) AS max_v,
                           COUNT(*) AS n
                    FROM telemetry_readings
                    WHERE sensor_id = ANY(:sensor_ids)
                      AND ts >= :ts_from AND ts < :ts_to
                      AND value_num IS NOT NULL
                    GROUP BY 1, 2
                    ORDER BY 1
                    """
                )
                result = await db.execute(
                    sql,
                    {
                        "interval": interval,
                        "sensor_ids": list(sensor_ids),
                        "ts_from": ts_from,
                        "ts_to": ts_to,
                    },
                )
        else:
            # SQLite fallback (sin time_bucket): agrupamos por minuto de
            # truncamiento simple. Suficiente para tests de smoke.
            sql = text(
                """
                SELECT strftime('%Y-%m-%dT%H:%M:00', ts) AS ts_bucket,
                       sensor_id,
                       AVG(value_num) AS avg_v,
                       MIN(value_num) AS min_v,
                       MAX(value_num) AS max_v,
                       COUNT(*) AS n
                FROM telemetry_readings
                WHERE sensor_id IN :sensor_ids
                  AND ts >= :ts_from AND ts < :ts_to
                  AND value_num IS NOT NULL
                GROUP BY 1, 2
                ORDER BY 1
                """
            ).bindparams(bindparam("sensor_ids", expanding=True))
            result = await db.execute(
                sql,
                {
                    "sensor_ids": [str(s) for s in sensor_ids],
                    "ts_from": ts_from.isoformat(),
                    "ts_to": ts_to.isoformat(),
                },
            )

        rows = result.all()
        return [
            {
                "ts": r.ts_bucket,
                "sensor_id": r.sensor_id,
                "value_num": float(r.avg_v) if r.avg_v is not None else None,
                "min_v": float(r.min_v) if r.min_v is not None else None,
                "max_v": float(r.max_v) if r.max_v is not None else None,
                "count": int(r.n),
            }
            for r in rows
        ]

    async def latest_per_sensor(
        self,
        db: AsyncSession,
        *,
        sensor_ids: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Ultima fila por sensor. Devuelve {sensor_id: {ts, value_num, value_json}}."""
        if not sensor_ids:
            return {}
        # Para Postgres seria DISTINCT ON (sensor_id) ORDER BY sensor_id, ts DESC.
        # Para portabilidad: subquery con max(ts) por sensor.
        sub = (
            select(
                TelemetryReading.sensor_id,
                func.max(TelemetryReading.ts).label("max_ts"),
            )
            .where(TelemetryReading.sensor_id.in_(sensor_ids))
            .group_by(TelemetryReading.sensor_id)
            .subquery()
        )
        stmt = select(TelemetryReading).join(
            sub,
            (TelemetryReading.sensor_id == sub.c.sensor_id)
            & (TelemetryReading.ts == sub.c.max_ts),
        )
        rows = (await db.execute(stmt)).scalars().all()
        return {
            r.sensor_id: {
                "ts": r.ts,
                "value_num": r.value_num,
                "value_json": r.value_json,
                "quality_flag": r.quality_flag,
            }
            for r in rows
        }

    async def touch_device_last_seen(
        self,
        db: AsyncSession,
        *,
        device_id: uuid.UUID,
        ts: datetime,
    ) -> None:
        from sqlalchemy import update
        await db.execute(
            update(Device)
            .where(Device.id == device_id)
            .values(last_seen_at=ts, status="online")
        )


__all__ = ["TelemetryRepository"]
