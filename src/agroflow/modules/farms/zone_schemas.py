"""Pydantic schemas para zonas (parcelas)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ZoneStatus = Literal["planning", "growing", "harvesting", "fallow"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


class ZoneDimensions(BaseModel):
    width_m: float | None = Field(default=None, ge=0)
    length_m: float | None = Field(default=None, ge=0)
    plant_spacing_m: float | None = Field(default=None, ge=0)


class ZoneCreateIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    crop_type: str | None = Field(default=None, max_length=120)
    crop_variety: str | None = Field(default=None, max_length=120)
    area_m2: float | None = Field(default=None, ge=0)
    plant_count: int | None = Field(default=None, ge=0)
    planting_date: date | None = None
    status: ZoneStatus = "planning"
    dimensions: ZoneDimensions | None = None
    thresholds: dict[str, dict[str, Any]] | None = None
    notes: str | None = None


class ZonePatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    crop_type: str | None = Field(default=None, max_length=120)
    crop_variety: str | None = Field(default=None, max_length=120)
    area_m2: float | None = Field(default=None, ge=0)
    plant_count: int | None = Field(default=None, ge=0)
    planting_date: date | None = None
    status: ZoneStatus | None = None
    dimensions: ZoneDimensions | None = None
    thresholds: dict[str, dict[str, Any]] | None = None
    notes: str | None = None


class ZoneOut(_Camel):
    id: uuid.UUID
    farm_id: uuid.UUID = Field(serialization_alias="farmId")
    name: str
    crop_type: str | None = Field(default=None, serialization_alias="cropType")
    crop_variety: str | None = Field(default=None, serialization_alias="cropVariety")
    area_m2: float | None = Field(default=None, serialization_alias="areaM2")
    plant_count: int | None = Field(default=None, serialization_alias="plantCount")
    planting_date: date | None = Field(default=None, serialization_alias="plantingDate")
    status: ZoneStatus
    dimensions_json: dict | None = Field(default=None, serialization_alias="dimensions")
    thresholds_json: dict | None = Field(default=None, serialization_alias="thresholds")
    notes: str | None = None
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = [
    "ZoneCreateIn", "ZoneDimensions", "ZoneOut", "ZonePatchIn", "ZoneStatus",
]
