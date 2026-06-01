"""Pydantic schemas del dashboard de zona.

Response de `GET /v1/zones/{zone_id}/dashboard`.

NOTA de estilo: a diferencia del resto de la API (que serializa en camelCase
para el frontend via serialization_alias), este endpoint expone su payload en
**snake_case** por contrato explicito del MVP movil (backend-blueprint.md §6.2).
Por eso estos modelos NO declaran alias y serializan los nombres de campo tal
cual.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

# Rango de la ventana de agregados estadisticos.
DashboardRange = Literal["24h", "7d", "30d"]

# Estado de un sensor frente a sus umbrales (calculado en el service).
ThresholdStatus = Literal["ideal", "warning", "critical", "no_threshold", "unknown"]


class _Model(BaseModel):
    # from_attributes permite construir desde filas/objetos cuando conviene.
    model_config = ConfigDict(from_attributes=True)


class ZoneMeta(_Model):
    """Metadatos minimos de la zona para pintar la cabecera."""

    id: uuid.UUID
    name: str
    farm_id: uuid.UUID
    crop_type: str | None
    status: str
    # Se devuelve tal cual esta en la columna `zones.thresholds_json`.
    thresholds_json: dict[str, Any] | None


class LatestReading(_Model):
    """Ultima lectura de un sensor."""

    ts: datetime
    value_num: float | None
    value_json: dict[str, Any] | None
    quality_flag: int


class StatsWindow(_Model):
    """Agregados de la ventana `range` para un sensor numerico."""

    range: DashboardRange
    avg: float | None
    min: float | None
    max: float | None
    count: int


class SensorDashboard(_Model):
    """Un sensor de la zona con su ultima lectura, stats y estado de umbral."""

    sensor_id: uuid.UUID
    sensor_type: str
    unit: str
    name: str | None
    device_id: uuid.UUID
    latest: LatestReading | None
    stats_window: StatsWindow | None
    threshold_status: ThresholdStatus


class ActuatorDashboard(_Model):
    """Estado actual de un actuador de la zona."""

    actuator_id: uuid.UUID
    actuator_type: str
    name: str | None
    channel: int
    current_state: str
    updated_at: datetime


class AlertDashboard(_Model):
    """Alerta abierta (no resuelta) de la zona.

    `severity` y `status` se devuelven con los valores reales del dominio
    (`low|med|high|critical` y `open|acked` respectivamente), no con los
    ejemplos del contrato — el modelo `Alert` manda.
    """

    id: uuid.UUID
    severity: str
    category: str
    message: str
    status: str
    created_at: datetime
    # `alerts` no tiene columna sensor_id; se intenta extraer de payload_json.
    sensor_id: uuid.UUID | None
    rule_id: uuid.UUID | None


class RuleExecutionDashboard(_Model):
    """Ejecucion reciente de una regla de la zona.

    `result` usa los valores reales del CHECK de `rule_executions`
    (`triggered|skipped|error`).
    """

    id: uuid.UUID
    rule_id: uuid.UUID
    rule_kind: str
    started_at: datetime
    ended_at: datetime | None
    result: str
    reason: str | None


class ZoneDashboardOut(_Model):
    """Snapshot completo de la pantalla principal de una parcela."""

    zone: ZoneMeta
    sensors: list[SensorDashboard]
    actuators: list[ActuatorDashboard]
    alerts_open: list[AlertDashboard]
    recent_rule_executions: list[RuleExecutionDashboard]
    generated_at: datetime


__all__ = [
    "ActuatorDashboard",
    "AlertDashboard",
    "DashboardRange",
    "LatestReading",
    "RuleExecutionDashboard",
    "SensorDashboard",
    "StatsWindow",
    "ThresholdStatus",
    "ZoneDashboardOut",
    "ZoneMeta",
]
