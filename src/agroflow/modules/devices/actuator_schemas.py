"""Pydantic schemas para Actuator."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ActuatorState = Literal["on", "off", "unknown", "fault"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class ActuatorCreateIn(BaseModel):
    device_id: uuid.UUID
    actuator_type: Annotated[str, Field(min_length=1, max_length=64)]
    name: str | None = Field(default=None, max_length=120)
    channel: Annotated[int, Field(ge=0, le=255)] = 0
    zone_id: uuid.UUID | None = None
    notes: str | None = None


class ActuatorPatchIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    current_state: ActuatorState | None = None
    zone_id: uuid.UUID | None = None
    notes: str | None = None


class ActuatorOut(_Camel):
    id: uuid.UUID
    device_id: uuid.UUID = Field(serialization_alias="deviceId")
    zone_id: uuid.UUID | None = Field(default=None, serialization_alias="zoneId")
    actuator_type: str = Field(serialization_alias="actuatorType")
    name: str | None = None
    channel: int
    current_state: ActuatorState = Field(serialization_alias="currentState")
    notes: str | None = None
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = ["ActuatorCreateIn", "ActuatorOut", "ActuatorPatchIn", "ActuatorState"]
