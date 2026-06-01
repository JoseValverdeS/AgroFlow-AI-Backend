"""Pydantic schemas del modulo telemetry.

- Payloads MQTT que recibimos (ReadingIn, HeartbeatIn).
- Respuestas REST (TelemetryPointOut, TelemetryHistoryOut, TelemetryLatestOut).

Los nombres de campos siguen el contrato del frontend (camelCase en wire,
snake_case en codigo).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# --- Payloads MQTT entrantes ----------------------------------------------


class ReadingIn(BaseModel):
    """Payload de `agroflow/<org>/<farm>/<zone>/<sensor>/reading`.

    Al menos uno de `v` o `vj` debe estar presente.
    `ts` en epoch seconds UTC; 0 = sin sync (subscriber lo rellena).
    """

    ts: Annotated[int, Field(ge=0, le=4_102_444_800)]  # 0 .. anio 2100
    v: float | None = None
    vj: dict[str, Any] | None = None
    u: str | None = None
    q: Annotated[int, Field(ge=0, le=255)] = 0

    @model_validator(mode="after")
    def _at_least_one_value(self) -> ReadingIn:
        if self.v is None and self.vj is None:
            raise ValueError("reading must have 'v' or 'vj'")
        return self


class HeartbeatIn(BaseModel):
    """Payload de `agroflow/<org>/<device>/heartbeat`."""

    ts: int = Field(ge=0)
    uptime_s: int | None = Field(default=None, ge=0)
    fw: str | None = Field(default=None, max_length=64)
    ip: str | None = Field(default=None, max_length=45)
    rssi: int | None = Field(default=None, ge=-150, le=0)
    free_heap_b: int | None = Field(default=None, ge=0)
    reset_reason: str | None = Field(default=None, max_length=32)


# --- Wire shapes (REST) ---------------------------------------------------

Bucket = Literal["raw", "1m", "5m", "1h", "1d"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
    )


class TelemetryPointOut(_Camel):
    """Un punto de la serie (raw o agregado)."""

    ts: datetime
    sensor_id: uuid.UUID = Field(serialization_alias="sensorId")
    value_num: float | None = Field(default=None, serialization_alias="value")
    value_json: dict | None = Field(default=None, serialization_alias="valueJson")
    quality_flag: int = Field(default=0, serialization_alias="quality")
    # Cuando es un bucket agregado, llevamos min/max/count (avg va en value_num)
    min_v: float | None = Field(default=None, serialization_alias="min")
    max_v: float | None = Field(default=None, serialization_alias="max")
    count: int | None = None


class SensorLatestOut(_Camel):
    sensor_id: uuid.UUID = Field(serialization_alias="sensorId")
    sensor_type: str = Field(serialization_alias="sensorType")
    unit: str
    last_ts: datetime | None = Field(default=None, serialization_alias="lastTs")
    last_value: float | None = Field(default=None, serialization_alias="lastValue")
    last_value_json: dict | None = Field(default=None, serialization_alias="lastValueJson")


__all__ = [
    "Bucket", "HeartbeatIn", "ReadingIn",
    "SensorLatestOut", "TelemetryPointOut",
]
