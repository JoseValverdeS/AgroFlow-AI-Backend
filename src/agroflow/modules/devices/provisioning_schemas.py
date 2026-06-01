"""Pydantic schemas para provisioning."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ProvisionedStatus = Literal["available", "claimed", "voided"]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# ============================================================ BATCH


class BatchCreateIn(BaseModel):
    """POST /v1/provisioning/batches (admin)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    template_id: uuid.UUID
    count: Annotated[int, Field(ge=1, le=10000)]
    notes: Annotated[str | None, Field(default=None, max_length=500)] = None


class ProvisionedDeviceOut(_Camel):
    id: uuid.UUID
    claim_code: str = Field(serialization_alias="claimCode")
    template_id: uuid.UUID = Field(serialization_alias="templateId")
    batch_id: uuid.UUID = Field(serialization_alias="batchId")
    status: ProvisionedStatus
    claimed_at: datetime | None = Field(default=None, serialization_alias="claimedAt")
    claimed_by_user_id: uuid.UUID | None = Field(
        default=None, serialization_alias="claimedByUserId"
    )
    claimed_by_org_id: uuid.UUID | None = Field(
        default=None, serialization_alias="claimedByOrgId"
    )
    device_id: uuid.UUID | None = Field(default=None, serialization_alias="deviceId")
    created_at: datetime = Field(serialization_alias="createdAt")


class BatchCreateOut(_Camel):
    batch_id: uuid.UUID = Field(serialization_alias="batchId")
    count: int
    items: list[ProvisionedDeviceOut]


# ============================================================ CLAIM


class ClaimDeviceIn(BaseModel):
    """POST /v1/devices/claim — usuario reclama un device con su codigo."""

    model_config = ConfigDict(str_strip_whitespace=True)

    claim_code: Annotated[str, Field(min_length=6, max_length=32)]
    zone_id: uuid.UUID | None = None
    name: Annotated[str | None, Field(default=None, max_length=200)] = None


# Reusamos DeviceRegisterOut existente para la respuesta de claim
# (incluye device + sensors + mqtt creds).


__all__ = [
    "BatchCreateIn",
    "BatchCreateOut",
    "ClaimDeviceIn",
    "ProvisionedDeviceOut",
    "ProvisionedStatus",
]
