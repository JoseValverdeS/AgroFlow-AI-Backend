"""Endpoints REST para actuators."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.devices.actuator_schemas import (
    ActuatorCreateIn,
    ActuatorOut,
    ActuatorPatchIn,
)
from agroflow.modules.devices.actuator_service import ActuatorService


def get_actuator_service() -> ActuatorService:
    return ActuatorService()


ServiceDep = Annotated[ActuatorService, Depends(get_actuator_service)]


# Anidado: GET por device
nested_router = APIRouter(
    prefix="/v1/devices/{device_id}/actuators", tags=["actuators"]
)


@nested_router.get("", response_model=list[ActuatorOut])
async def list_by_device(
    device_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> list[ActuatorOut]:
    return await service.list_by_device(db, user=user, device_id=device_id)


# Plano: CRUD individual
router = APIRouter(prefix="/v1/actuators", tags=["actuators"])


@router.post("", response_model=ActuatorOut, status_code=status.HTTP_201_CREATED)
async def create_actuator(
    payload: ActuatorCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ActuatorOut:
    return await service.create(db, user=user, payload=payload)


@router.get("/{actuator_id}", response_model=ActuatorOut)
async def get_actuator(
    actuator_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ActuatorOut:
    return await service.get(db, user=user, actuator_id=actuator_id)


@router.patch("/{actuator_id}", response_model=ActuatorOut)
async def patch_actuator(
    actuator_id: uuid.UUID,
    payload: ActuatorPatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ActuatorOut:
    return await service.patch(db, user=user, actuator_id=actuator_id, payload=payload)


@router.delete("/{actuator_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_actuator(
    actuator_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete(db, user=user, actuator_id=actuator_id)


__all__ = ["get_actuator_service", "nested_router", "router"]
