"""Pydantic schemas para IrrigationRule (Rule con kind='irrigation').

Estas reglas definen *cuando* abrir un actuador de riego automaticamente.
Por diseno (blueprint, restriccion offline-first), el motor que las evalua
vive en el edge (Raspberry Pi). El backend solo administra las definiciones
y las publica; el edge las consume y dispara comandos `source='edge'` o
`source='rule'`.

Shape de `spec_json`:

```json
{
  "trigger": {
    "sensor_type": "soil_moisture",
    "operator": "lt" | "gt" | "lte" | "gte",
    "threshold": 30.0,
    "window_s": 300                     // opcional, segundos continuos
  },
  "action": {
    "actuator_id": "uuid",
    "action": "pulse" | "on" | "off",
    "duration_s": 300                   // requerido si action == 'pulse'
  },
  "cooldown_s": 1800,                   // opcional: tiempo entre activaciones
  "schedule": {                         // opcional: solo activar en ventanas
    "hours": [6, 7, 8, 18, 19],         // hora local de la finca
    "weekdays": [0,1,2,3,4,5,6]
  }
}
```

Notas:
- El motor edge debe respetar `cooldown_s` para evitar oscilar.
- `schedule.hours` y `schedule.weekdays` son listas; vacias o ausentes
  significan "siempre".
- `source='system'` queda reservado para reglas auto-generadas por el
  backend si en el futuro decidimos seedear riego por defecto desde
  thresholds. Hoy todas las irrigation rules son `source='user'`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

IrrigationOperator = Literal["lt", "gt", "lte", "gte"]
IrrigationAction = Literal["on", "off", "pulse"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# ----------------------------------------------------------------- Spec


class IrrigationTrigger(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    sensor_type: Annotated[str, Field(min_length=2, max_length=64)]
    operator: IrrigationOperator
    threshold: float
    window_s: Annotated[int | None, Field(default=None, ge=0, le=3600)] = None


class IrrigationActionSpec(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    actuator_id: uuid.UUID
    action: IrrigationAction = "pulse"
    duration_s: Annotated[int | None, Field(default=None, ge=1, le=3600)] = None

    @model_validator(mode="after")
    def _pulse_requires_duration(self) -> IrrigationActionSpec:
        if self.action == "pulse" and self.duration_s is None:
            raise ValueError("action=pulse requiere duration_s (1..3600).")
        return self


class IrrigationSchedule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    hours: list[Annotated[int, Field(ge=0, le=23)]] | None = None
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = None


class IrrigationRuleSpec(BaseModel):
    """Spec_json para reglas kind='irrigation'."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    trigger: IrrigationTrigger
    action: IrrigationActionSpec
    cooldown_s: Annotated[int | None, Field(default=None, ge=0, le=86400)] = None
    schedule: IrrigationSchedule | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True, mode="json")


# ----------------------------------------------------------------- Inputs


class IrrigationRuleCreateIn(BaseModel):
    """POST /v1/zones/{zone_id}/irrigation-rules."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Annotated[str, Field(min_length=2, max_length=200)]
    description: str | None = None
    enabled: bool = True
    priority: Annotated[int, Field(ge=0, le=1000)] = 100
    spec: IrrigationRuleSpec


class IrrigationRulePatchIn(BaseModel):
    """PATCH /v1/irrigation-rules/{id}."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Annotated[str | None, Field(default=None, min_length=2, max_length=200)] = None
    description: str | None = None
    enabled: bool | None = None
    priority: Annotated[int | None, Field(default=None, ge=0, le=1000)] = None
    spec: IrrigationRuleSpec | None = None


# ----------------------------------------------------------------- Outputs


class IrrigationRuleOut(_Camel):
    id: uuid.UUID
    zone_id: uuid.UUID = Field(serialization_alias="zoneId")
    name: str
    description: str | None = None
    kind: Literal["irrigation"] = "irrigation"
    source: Literal["user", "system"]
    enabled: bool
    priority: int
    spec: dict[str, Any] = Field(serialization_alias="spec")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = [
    "IrrigationAction",
    "IrrigationActionSpec",
    "IrrigationOperator",
    "IrrigationRuleCreateIn",
    "IrrigationRuleOut",
    "IrrigationRulePatchIn",
    "IrrigationRuleSpec",
    "IrrigationSchedule",
    "IrrigationTrigger",
]
