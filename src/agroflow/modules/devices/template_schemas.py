"""Pydantic schemas para DeviceTemplate."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DeviceKind = Literal["pi", "mcu", "camera", "gateway"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class DeviceTemplateCreateIn(BaseModel):
    vendor: Annotated[str, Field(min_length=1, max_length=64)]
    model_code: Annotated[str, Field(min_length=1, max_length=64)]
    display_name: Annotated[str, Field(min_length=1, max_length=120)]
    description: str | None = None
    device_kind: DeviceKind
    hardware_json: dict[str, Any] = Field(default_factory=dict)
    peripherals_json: dict[str, Any] = Field(default_factory=dict)
    suggested_roles: list[str] = Field(default_factory=list)
    sensor_blueprint: dict[str, Any] | None = None


class DeviceTemplatePatchIn(BaseModel):
    vendor: str | None = Field(default=None, min_length=1, max_length=64)
    model_code: str | None = Field(default=None, min_length=1, max_length=64)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    device_kind: DeviceKind | None = None
    hardware_json: dict[str, Any] | None = None
    peripherals_json: dict[str, Any] | None = None
    suggested_roles: list[str] | None = None
    sensor_blueprint: dict[str, Any] | None = None
    is_active: bool | None = None


class DeviceTemplateOut(_Camel):
    id: uuid.UUID
    org_id: uuid.UUID | None = Field(default=None, serialization_alias="orgId")
    vendor: str
    model_code: str = Field(serialization_alias="modelCode")
    display_name: str = Field(serialization_alias="displayName")
    description: str | None = None
    device_kind: DeviceKind = Field(serialization_alias="deviceKind")
    hardware_json: dict = Field(serialization_alias="hardware")
    peripherals_json: dict = Field(serialization_alias="peripherals")
    suggested_roles: list[str] = Field(serialization_alias="suggestedRoles")
    sensor_blueprint: dict | None = Field(default=None, serialization_alias="sensorBlueprint")
    is_preset: bool = Field(serialization_alias="isPreset")
    is_active: bool = Field(serialization_alias="isActive")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = [
    "DeviceKind", "DeviceTemplateCreateIn", "DeviceTemplateOut",
    "DeviceTemplatePatchIn",
]
