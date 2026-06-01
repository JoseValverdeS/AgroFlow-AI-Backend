"""Pydantic schemas para Alert."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AlertSeverity = Literal["low", "med", "high", "critical"]
AlertStatus = Literal["open", "acked", "resolved"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class AlertOut(_Camel):
    id: uuid.UUID
    zone_id: uuid.UUID = Field(serialization_alias="zoneId")
    rule_id: uuid.UUID | None = Field(default=None, serialization_alias="ruleId")
    severity: AlertSeverity
    category: str
    message: str
    payload_json: dict[str, Any] | None = Field(
        default=None, serialization_alias="payload"
    )
    status: AlertStatus
    ack_at: datetime | None = Field(default=None, serialization_alias="ackAt")
    ack_by: uuid.UUID | None = Field(default=None, serialization_alias="ackBy")
    resolved_at: datetime | None = Field(default=None, serialization_alias="resolvedAt")
    resolved_by: uuid.UUID | None = Field(default=None, serialization_alias="resolvedBy")
    snoozed_until: datetime | None = Field(default=None, serialization_alias="snoozedUntil")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class SnoozeIn(BaseModel):
    """Body de POST /v1/alerts/{id}/snooze."""

    model_config = ConfigDict(str_strip_whitespace=True)

    hours: Annotated[int, Field(ge=1, le=168)] = 4  # max 1 semana


__all__ = ["AlertOut", "AlertSeverity", "AlertStatus", "SnoozeIn"]
