"""Acceso a datos para el dashboard de zona.

Queries propias del dashboard (no se reutilizan repos ajenos para mantener el
modulo autocontenido y poder optimizar cada query). Todas filtran por org via
el JOIN `zones -> farms` salvo donde el caller ya valido la zona.

Portabilidad: el endpoint corre sobre TimescaleDB en prod, pero la suite de
tests usa SQLite en memoria. Por eso las queries con sintaxis Postgres-only
(`DISTINCT ON`, continuous aggregate `telemetry_readings_1m`) tienen un fallback
portable en SQLAlchemy core que funciona en ambos dialectos.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.alerts.models import Alert
from agroflow.modules.devices.models import Actuator, Sensor, SensorType
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.irrigation.models import Rule, RuleExecution
from agroflow.modules.telemetry.models import TelemetryReading

# Caps de payload (defensa vs zonas anomalas).
MAX_ALERTS = 50
MAX_RULE_EXECUTIONS = 10

# Rank de severidad para ordenar (critical primero). Valores reales del
# CHECK de `alerts.severity`.
_SEVERITY_RANK = {"critical": 3, "high": 2, "med": 1, "low": 0}

# Vista del continuous aggregate de 1 minuto (backend-blueprint.md §7.2).
_CAGG_1M = "telemetry_readings_1m"


def _dialect(db: AsyncSession) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind else "postgresql"


class DashboardRepository:
    # --------------------------------------------------------------- sensors

    async def list_sensors(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """Sensores de la zona (filtrado por org) + su `value_kind` del catalogo.

        1 sola query con outerjoin a sensor_types (por FK o, legacy, por code).
        """
        stmt = (
            select(
                Sensor.id.label("sensor_id"),
                Sensor.sensor_type.label("sensor_type"),
                Sensor.unit.label("unit"),
                Sensor.name.label("name"),
                Sensor.device_id.label("device_id"),
                SensorType.value_kind.label("value_kind"),
            )
            .join(Zone, Zone.id == Sensor.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .outerjoin(
                SensorType,
                (SensorType.id == Sensor.sensor_type_id)
                | (
                    Sensor.sensor_type_id.is_(None)
                    & (SensorType.code == Sensor.sensor_type)
                ),
            )
            .where(Sensor.zone_id == zone_id, Farm.org_id == org_id)
            .order_by(Sensor.sensor_type.asc())
        )
        rows = (await db.execute(stmt)).all()
        return [
            {
                "sensor_id": r.sensor_id,
                "sensor_type": r.sensor_type,
                "unit": r.unit,
                "name": r.name,
                "device_id": r.device_id,
                "value_kind": r.value_kind,
            }
            for r in rows
        ]

    # --------------------------------------------------------- latest reading

    async def latest_per_sensor(
        self, db: AsyncSession, *, sensor_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """Ultima lectura por sensor en 1 query.

        Postgres: `DISTINCT ON (sensor_id) ... ORDER BY sensor_id, ts DESC`.
        SQLite (tests): subquery con max(ts) por sensor (portable).
        """
        if not sensor_ids:
            return {}

        if _dialect(db) == "postgresql":
            sql = text(
                """
                SELECT DISTINCT ON (sensor_id)
                       sensor_id, ts, value_num, value_json, quality_flag
                FROM telemetry_readings
                WHERE sensor_id = ANY(:ids)
                ORDER BY sensor_id, ts DESC
                """
            )
            rows = (
                await db.execute(sql, {"ids": list(sensor_ids)})
            ).mappings().all()
            return {
                r["sensor_id"]: {
                    "ts": r["ts"],
                    "value_num": r["value_num"],
                    "value_json": r["value_json"],
                    "quality_flag": r["quality_flag"],
                }
                for r in rows
            }

        # Fallback portable (SQLite): max(ts) por sensor.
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
        rows2 = (await db.execute(stmt)).scalars().all()
        return {
            r.sensor_id: {
                "ts": r.ts,
                "value_num": r.value_num,
                "value_json": r.value_json,
                "quality_flag": r.quality_flag,
            }
            for r in rows2
        }

    # ---------------------------------------------------------- window stats

    async def stats_window(
        self,
        db: AsyncSession,
        *,
        sensor_ids: Sequence[uuid.UUID],
        cutoff: datetime,
    ) -> dict[uuid.UUID, dict[str, Any]]:
        """avg/min/max/count por sensor en la ventana [cutoff, now].

        Prefiere el continuous aggregate `telemetry_readings_1m` (Postgres) y
        cae a la tabla raw si la vista no existe o el dialecto no es Postgres.
        Solo agrega lecturas numericas (value_num IS NOT NULL).
        """
        if not sensor_ids:
            return {}

        if _dialect(db) == "postgresql" and await self._cagg_exists(db):
            # avg ponderado por n (avg de avgs por minuto seria incorrecto).
            sql = text(
                f"""
                SELECT sensor_id,
                       SUM(avg_value * n) / NULLIF(SUM(n), 0) AS avg_v,
                       MIN(min_value)                          AS min_v,
                       MAX(max_value)                          AS max_v,
                       SUM(n)                                  AS cnt
                FROM {_CAGG_1M}
                WHERE sensor_id = ANY(:ids) AND bucket >= :cutoff
                GROUP BY sensor_id
                """  # noqa: S608 - _CAGG_1M es constante interna, no input.
            )
            rows = (
                await db.execute(sql, {"ids": list(sensor_ids), "cutoff": cutoff})
            ).mappings().all()
            return {
                r["sensor_id"]: {
                    "avg": float(r["avg_v"]) if r["avg_v"] is not None else None,
                    "min": float(r["min_v"]) if r["min_v"] is not None else None,
                    "max": float(r["max_v"]) if r["max_v"] is not None else None,
                    "count": int(r["cnt"] or 0),
                }
                for r in rows
            }

        # Fallback portable: agregacion directa sobre la raw.
        stmt = (
            select(
                TelemetryReading.sensor_id.label("sensor_id"),
                func.avg(TelemetryReading.value_num).label("avg_v"),
                func.min(TelemetryReading.value_num).label("min_v"),
                func.max(TelemetryReading.value_num).label("max_v"),
                func.count().label("cnt"),
            )
            .where(
                TelemetryReading.sensor_id.in_(sensor_ids),
                TelemetryReading.ts >= cutoff,
                TelemetryReading.value_num.is_not(None),
            )
            .group_by(TelemetryReading.sensor_id)
        )
        rows2 = (await db.execute(stmt)).all()
        return {
            r.sensor_id: {
                "avg": float(r.avg_v) if r.avg_v is not None else None,
                "min": float(r.min_v) if r.min_v is not None else None,
                "max": float(r.max_v) if r.max_v is not None else None,
                "count": int(r.cnt or 0),
            }
            for r in rows2
        }

    async def _cagg_exists(self, db: AsyncSession) -> bool:
        """True si la vista del continuous aggregate de 1m existe en la DB."""
        row = await db.execute(
            text("SELECT 1 FROM pg_class WHERE relname = :v"),
            {"v": _CAGG_1M},
        )
        return row.first() is not None

    # ------------------------------------------------------------- actuators

    async def list_actuators(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID
    ) -> list[Actuator]:
        stmt = (
            select(Actuator)
            .join(Zone, Zone.id == Actuator.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Actuator.zone_id == zone_id, Farm.org_id == org_id)
            .order_by(Actuator.channel.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    # ---------------------------------------------------------------- alerts

    async def open_alerts(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID
    ) -> list[Alert]:
        """Alertas no resueltas (open/acked), critical primero, recientes antes."""
        severity_rank = case(_SEVERITY_RANK, value=Alert.severity, else_=-1)
        stmt = (
            select(Alert)
            .join(Zone, Zone.id == Alert.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Alert.zone_id == zone_id,
                Farm.org_id == org_id,
                Alert.status.in_(("open", "acked")),
            )
            .order_by(severity_rank.desc(), Alert.created_at.desc())
            .limit(MAX_ALERTS)
        )
        return list((await db.execute(stmt)).scalars().all())

    # ------------------------------------------------------- rule executions

    async def recent_rule_executions(
        self, db: AsyncSession, *, zone_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """Ultimas N ejecuciones de reglas de la zona (con el kind de la regla)."""
        stmt = (
            select(
                RuleExecution.id.label("id"),
                RuleExecution.rule_id.label("rule_id"),
                Rule.kind.label("rule_kind"),
                RuleExecution.started_at.label("started_at"),
                RuleExecution.ended_at.label("ended_at"),
                RuleExecution.result.label("result"),
                RuleExecution.reason.label("reason"),
            )
            .join(Rule, Rule.id == RuleExecution.rule_id)
            .where(Rule.zone_id == zone_id)
            .order_by(RuleExecution.started_at.desc())
            .limit(MAX_RULE_EXECUTIONS)
        )
        rows = (await db.execute(stmt)).all()
        return [
            {
                "id": r.id,
                "rule_id": r.rule_id,
                "rule_kind": r.rule_kind,
                "started_at": r.started_at,
                "ended_at": r.ended_at,
                "result": r.result,
                "reason": r.reason,
            }
            for r in rows
        ]


__all__ = ["MAX_ALERTS", "MAX_RULE_EXECUTIONS", "DashboardRepository"]
