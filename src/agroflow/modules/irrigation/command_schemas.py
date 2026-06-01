"""Pydantic schemas para Command (irrigation y actuator generico)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

CommandAction = Literal["on", "off", "pulse"]
CommandStatus = Literal[
    "queued", "dispatched", "ack", "failed", "expired", "cancelled"
]
CommandSource = Literal["manual", "rule", "edge"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class IrrigationRunIn(BaseModel):
    """POST /v1/commands/irrigation/run."""

    zone_id: uuid.UUID
    actuator_id: uuid.UUID
    action: CommandAction = "pulse"
    duration_s: Annotated[int | None, Field(default=None, ge=1, le=3600)] = None


class ActuatorCommandIn(BaseModel):
    """POST /v1/commands/actuator (mas generico)."""

    actuator_id: uuid.UUID
    action: CommandAction
    duration_s: Annotated[int | None, Field(default=None, ge=1, le=3600)] = None


class CommandCancelIn(BaseModel):
    """Body opcional de DELETE /v1/commands/{id}."""

    model_config = ConfigDict(str_strip_whitespace=True)

    reason: Annotated[str | None, Field(default=None, max_length=500)] = None


class CommandCancelOut(_Camel):
    """Respuesta de DELETE /v1/commands/{id}."""

    command_id: uuid.UUID = Field(serialization_alias="commandId")
    status: CommandStatus
    cancelled_at: datetime | None = Field(
        default=None, serialization_alias="cancelledAt"
    )
    cancelled_by: uuid.UUID | None = Field(
        default=None, serialization_alias="cancelledBy"
    )
    reason: str | None = None


class CommandOut(_Camel):
    id: uuid.UUID = Field(serialization_alias="commandId")
    zone_id: uuid.UUID = Field(serialization_alias="zoneId")
    actuator_id: uuid.UUID = Field(serialization_alias="actuatorId")
    actor_user_id: uuid.UUID | None = Field(default=None, serialization_alias="actorUserId")
    source: CommandSource
    action: CommandAction
    duration_s: int | None = Field(default=None, serialization_alias="durationS")
    status: CommandStatus
    requested_at: datetime = Field(serialization_alias="requestedAt")
    dispatched_at: datetime | None = Field(default=None, serialization_alias="dispatchedAt")
    ack_at: datetime | None = Field(default=None, serialization_alias="ackAt")
    error: str | None = None


__all__ = [
    "ActuatorCommandIn", "CommandAction", "CommandCancelIn", "CommandCancelOut",
    "CommandOut", "CommandSource", "CommandStatus", "IrrigationRunIn",
]
