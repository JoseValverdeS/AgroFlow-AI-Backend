"""Endpoints REST de provisioning + claim."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.api.rate_limit import rate_limit
from agroflow.modules.devices.provisioning_schemas import (
    BatchCreateIn,
    BatchCreateOut,
    ClaimDeviceIn,
    ProvisionedDeviceOut,
)
from agroflow.modules.devices.provisioning_service import ProvisioningService
from agroflow.modules.devices.schemas import DeviceRegisterOut


def get_provisioning_service() -> ProvisioningService:
    return ProvisioningService()


ServiceDep = Annotated[ProvisioningService, Depends(get_provisioning_service)]


# ----------------------------------------------------------------- BATCHES
provisioning_router = APIRouter(
    prefix="/v1/provisioning", tags=["provisioning"]
)


@provisioning_router.post(
    "/batches",
    response_model=BatchCreateOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_batch(
    payload: BatchCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> BatchCreateOut:
    return await service.create_batch(db, user=user, payload=payload)


@provisioning_router.get(
    "/batches/{batch_id}",
    response_model=list[ProvisionedDeviceOut],
)
async def list_batch(
    batch_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> list[ProvisionedDeviceOut]:
    return await service.list_batch(db, user=user, batch_id=batch_id)


# ----------------------------------------------------------------- CLAIM
claim_router = APIRouter(prefix="/v1/devices", tags=["provisioning"])


@claim_router.post(
    "/claim",
    response_model=DeviceRegisterOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("device_claim", limit=5, window_s=60))],
)
async def claim_device(
    payload: ClaimDeviceIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceRegisterOut:
    """Reclama un device pre-provisioned con su claim_code (del QR)."""
    return await service.claim(db, user=user, payload=payload)


__all__ = ["claim_router", "get_provisioning_service", "provisioning_router"]
