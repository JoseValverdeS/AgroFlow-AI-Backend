"""Pydantic schemas para AuditLog (solo lectura)."""

from __future__ import annotations

import uuid
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ActorType = Literal["user", "device", "system"]


class AuditLogOut(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
    )

    id: uuid.UUID
    org_id: uuid.UUID = Field(serialization_alias="orgId")
    actor_type: ActorType = Field(serialization_alias="actorType")
    actor_id: uuid.UUID | None = Field(default=None, serialization_alias="actorId")
    entity: str
    entity_id: uuid.UUID | None = Field(default=None, serialization_alias="entityId")
    action: str
    ts: datetime
    payload_json: dict[str, Any] | None = Field(
        default=None, serialization_alias="payload"
    )
    ip: str | None = None
    user_agent: str | None = Field(default=None, serialization_alias="userAgent")

    @field_validator("ip", mode="before")
    @classmethod
    def _coerce_ip(cls, v: Any) -> str | None:
        """SQLAlchemy/asyncpg devuelve INET como IPv4Address|IPv6Address."""
        if v is None:
            return None
        if isinstance(v, (IPv4Address, IPv6Address)):
            return str(v)
        return v


__all__ = ["ActorType", "AuditLogOut"]
