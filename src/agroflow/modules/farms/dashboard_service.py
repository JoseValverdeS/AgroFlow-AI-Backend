"""Orquestacion del dashboard de zona.

Arma el snapshot de `GET /v1/zones/{zone_id}/dashboard`:
  1. valida que la zona pertenece a la org del usuario (multi-tenant) -> 404,
  2. lanza las queries del repo (secuenciales: 1 sola AsyncSession, dataset
     chico => bien por debajo de 200ms),
  3. calcula `threshold_status` por sensor leyendo `zone.thresholds_json`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.farms.dashboard_repository import DashboardRepository
from agroflow.modules.farms.dashboard_schemas import (
    ActuatorDashboard,
    AlertDashboard,
    DashboardRange,
    LatestReading,
    RuleExecutionDashboard,
    SensorDashboard,
    StatsWindow,
    ThresholdStatus,
    ZoneDashboardOut,
    ZoneMeta,
)
from agroflow.modules.farms.zone_repository import ZoneRepository
from agroflow.modules.identity.models import User

log = get_logger(__name__)

# range -> ventana temporal de los agregados.
_RANGE_DELTA: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def compute_threshold_status(
    *,
    value_num: float | None,
    value_kind: str | None,
    threshold: dict[str, Any] | None,
) -> ThresholdStatus:
    """Estado de un sensor frente a su umbral (ThresholdMap, frontend §8).

    Reglas (en orden):
      - sensor de tipo json (vision_event, etc.)  -> "no_threshold"
      - sin lectura numerica                       -> "unknown"
      - sin umbral o umbral deshabilitado          -> "no_threshold"
      - fuera de critical[Min|Max]                 -> "critical"
      - fuera de ideal[Min|Max]                    -> "warning"
      - dentro del rango ideal                     -> "ideal"
    """
    if value_kind == "json":
        return "no_threshold"
    if value_num is None:
        return "unknown"
    if not threshold or not threshold.get("enabled", False):
        return "no_threshold"

    crit_min = threshold.get("criticalMin")
    crit_max = threshold.get("criticalMax")
    ideal_min = threshold.get("idealMin")
    ideal_max = threshold.get("idealMax")

    if (crit_min is not None and value_num < crit_min) or (
        crit_max is not None and value_num > crit_max
    ):
        return "critical"
    if (ideal_min is not None and value_num < ideal_min) or (
        ideal_max is not None and value_num > ideal_max
    ):
        return "warning"
    return "ideal"


def _alert_sensor_id(payload_json: dict[str, Any] | None) -> uuid.UUID | None:
    """`alerts` no tiene columna sensor_id; se intenta leer de payload_json."""
    if not payload_json:
        return None
    raw = payload_json.get("sensor_id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


class ZoneDashboardService:
    """Construye el agregado de pantalla principal de una parcela."""

    def __init__(
        self,
        zone_repo: ZoneRepository | None = None,
        repo: DashboardRepository | None = None,
    ) -> None:
        self.zone_repo = zone_repo or ZoneRepository()
        self.repo = repo or DashboardRepository()

    async def get(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        range_: DashboardRange = "24h",
    ) -> ZoneDashboardOut:
        # 1. Multi-tenant: la zona debe pertenecer a una finca de la org.
        zone = await self.zone_repo.get_by_id(
            db, zone_id=zone_id, org_id=user.org_id
        )
        if zone is None:
            # Mismo mensaje exista o no la zona (no filtrar existencia).
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Parcela no encontrada.",
            )

        thresholds: dict[str, Any] = zone.thresholds_json or {}

        # 2. Sensores + datos asociados.
        sensors = await self.repo.list_sensors(
            db, zone_id=zone_id, org_id=user.org_id
        )
        sensor_ids = [s["sensor_id"] for s in sensors]

        latest_map = await self.repo.latest_per_sensor(db, sensor_ids=sensor_ids)
        cutoff = datetime.now(UTC) - _RANGE_DELTA[range_]
        stats_map = await self.repo.stats_window(
            db, sensor_ids=sensor_ids, cutoff=cutoff
        )

        sensor_out: list[SensorDashboard] = []
        for s in sensors:
            row = latest_map.get(s["sensor_id"])
            latest = (
                LatestReading(
                    ts=row["ts"],
                    value_num=row["value_num"],
                    value_json=row["value_json"],
                    quality_flag=row["quality_flag"],
                )
                if row
                else None
            )

            st = stats_map.get(s["sensor_id"])
            stats = (
                StatsWindow(
                    range=range_,
                    avg=st["avg"],
                    min=st["min"],
                    max=st["max"],
                    count=st["count"],
                )
                if st and st["count"] > 0
                else None
            )

            status = compute_threshold_status(
                value_num=latest.value_num if latest else None,
                value_kind=s["value_kind"],
                threshold=thresholds.get(s["sensor_type"]),
            )

            sensor_out.append(
                SensorDashboard(
                    sensor_id=s["sensor_id"],
                    sensor_type=s["sensor_type"],
                    unit=s["unit"],
                    name=s["name"],
                    device_id=s["device_id"],
                    latest=latest,
                    stats_window=stats,
                    threshold_status=status,
                )
            )

        # 3. Actuadores.
        actuators = await self.repo.list_actuators(
            db, zone_id=zone_id, org_id=user.org_id
        )
        actuator_out = [
            ActuatorDashboard(
                actuator_id=a.id,
                actuator_type=a.actuator_type,
                name=a.name,
                channel=a.channel,
                current_state=a.current_state,
                updated_at=a.updated_at,
            )
            for a in actuators
        ]

        # 4. Alertas abiertas.
        alerts = await self.repo.open_alerts(
            db, zone_id=zone_id, org_id=user.org_id
        )
        alert_out = [
            AlertDashboard(
                id=al.id,
                severity=al.severity,
                category=al.category,
                message=al.message,
                status=al.status,
                created_at=al.created_at,
                sensor_id=_alert_sensor_id(al.payload_json),
                rule_id=al.rule_id,
            )
            for al in alerts
        ]

        # 5. Ejecuciones de regla recientes.
        execs = await self.repo.recent_rule_executions(db, zone_id=zone_id)
        exec_out = [
            RuleExecutionDashboard(
                id=e["id"],
                rule_id=e["rule_id"],
                rule_kind=e["rule_kind"],
                started_at=e["started_at"],
                ended_at=e["ended_at"],
                result=e["result"],
                reason=e["reason"],
            )
            for e in execs
        ]

        return ZoneDashboardOut(
            zone=ZoneMeta(
                id=zone.id,
                name=zone.name,
                farm_id=zone.farm_id,
                crop_type=zone.crop_type,
                status=zone.status,
                thresholds_json=zone.thresholds_json,
            ),
            sensors=sensor_out,
            actuators=actuator_out,
            alerts_open=alert_out,
            recent_rule_executions=exec_out,
            generated_at=datetime.now(UTC),
        )


__all__ = ["ZoneDashboardService", "compute_threshold_status"]
