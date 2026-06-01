"""Pydantic schemas para AlertRule (Rule con kind='alert').

`spec_json` para reglas de alerta sigue este shape:

```json
{
  "sensor_type": "soil_moisture",   // canónico (del catálogo SensorType)
  "operator": "lt"|"gt"|"lte"|"gte"|"outside",
  "threshold": 25.0,                // requerido si operator != "outside"
  "min": 25.0, "max": 35.0,         // requeridos si operator == "outside"
  "severity": "low"|"med"|"high"|"critical",
  "window_s": 60,                   // opcional: requerir N segs continuos
  "category": "moisture_low"        // categoria libre para agrupar alerts
}
```

Las reglas `source='system'` se generan/regeneran desde
`zones.thresholds_json`. Las `source='user'` se manejan via CRUD.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RuleOperator = Literal["lt", "gt", "lte", "gte", "outside"]
RuleSeverity = Literal["low", "med", "high", "critical"]
RuleSource = Literal["user", "system"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# =========================================================== Spec interno


class AlertRuleSpec(BaseModel):
    """Validación del `spec_json` para reglas de alerta."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    sensor_type: Annotated[str, Field(min_length=2, max_length=64)]
    operator: RuleOperator
    severity: RuleSeverity
    threshold: float | None = None
    min: float | None = None
    max: float | None = None
    window_s: Annotated[int | None, Field(default=None, ge=0, le=3600)] = None
    category: Annotated[str, Field(min_length=2, max_length=64)]

    @model_validator(mode="after")
    def _check_consistency(self) -> AlertRuleSpec:
        if self.operator == "outside":
            if self.min is None or self.max is None:
                raise ValueError(
                    "operator 'outside' requiere campos 'min' y 'max'."
                )
            if self.min > self.max:
                raise ValueError("'min' no puede ser mayor que 'max'.")
        else:
            if self.threshold is None:
                raise ValueError(
                    "operadores lt/gt/lte/gte requieren 'threshold'."
                )
        return self

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


# =========================================================== Inputs


class AlertRuleCreateIn(BaseModel):
    """POST /v1/zones/{zone_id}/alert-rules."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Annotated[str, Field(min_length=2, max_length=200)]
    description: str | None = None
    enabled: bool = True
    priority: Annotated[int, Field(ge=0, le=1000)] = 100
    spec: AlertRuleSpec


class AlertRulePatchIn(BaseModel):
    """PATCH /v1/alert-rules/{id}."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: Annotated[str | None, Field(default=None, min_length=2, max_length=200)] = None
    description: str | None = None
    enabled: bool | None = None
    priority: Annotated[int | None, Field(default=None, ge=0, le=1000)] = None
    spec: AlertRuleSpec | None = None


# =========================================================== Outputs


class AlertRuleOut(_Camel):
    id: uuid.UUID = Field(serialization_alias="id")
    zone_id: uuid.UUID = Field(serialization_alias="zoneId")
    name: str
    description: str | None = None
    kind: Literal["alert"] = "alert"
    source: RuleSource
    enabled: bool
    priority: int
    spec: dict[str, Any] = Field(serialization_alias="spec")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = [
    "AlertRuleCreateIn",
    "AlertRuleOut",
    "AlertRulePatchIn",
    "AlertRuleSpec",
    "RuleOperator",
    "RuleSeverity",
    "RuleSource",
]
