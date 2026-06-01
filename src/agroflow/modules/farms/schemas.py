"""Pydantic v2 schemas del modulo `farms`."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class _CamelModel(BaseModel):
    """Base que serializa con alias camelCase y acepta snake_case en entrada."""

    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# -------------------------------------------------------------------- inputs


class FarmCreateIn(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    location_lat: Annotated[float | None, Field(default=None, ge=-90, le=90)] = None
    location_lon: Annotated[float | None, Field(default=None, ge=-180, le=180)] = None
    area_m2: Annotated[float | None, Field(default=None, ge=0)] = None
    notes: str | None = None


class FarmPatchIn(BaseModel):
    """Patch parcial; campos None significan 'no tocar'."""

    name: Annotated[str | None, Field(default=None, min_length=1, max_length=200)] = None
    location_lat: Annotated[float | None, Field(default=None, ge=-90, le=90)] = None
    location_lon: Annotated[float | None, Field(default=None, ge=-180, le=180)] = None
    area_m2: Annotated[float | None, Field(default=None, ge=0)] = None
    notes: str | None = None


# ------------------------------------------------------------------- outputs


class FarmOut(_CamelModel):
    id: uuid.UUID
    org_id: uuid.UUID = Field(serialization_alias="orgId")
    name: str
    location_lat: float | None = Field(default=None, serialization_alias="locationLat")
    location_lon: float | None = Field(default=None, serialization_alias="locationLon")
    area_m2: float | None = Field(default=None, serialization_alias="areaM2")
    notes: str | None = None
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


__all__ = ["FarmCreateIn", "FarmOut", "FarmPatchIn"]
