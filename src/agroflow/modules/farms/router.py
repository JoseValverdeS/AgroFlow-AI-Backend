"""Endpoints REST del modulo `farms`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.farms.schemas import FarmCreateIn, FarmOut, FarmPatchIn
from agroflow.modules.farms.service import FarmService


def get_farm_service() -> FarmService:
    """Dependency factory para que los tests puedan sobreescribir."""
    return FarmService()


ServiceDep = Annotated[FarmService, Depends(get_farm_service)]


farms_router = APIRouter(prefix="/v1/farms", tags=["farms"])


@farms_router.get("", response_model=list[FarmOut])
async def list_farms(
    user: CurrentUser, db: DbDep, service: ServiceDep
) -> list[FarmOut]:
    """Lista todas las fincas de la organizacion del JWT."""
    return await service.list_farms(db, user=user)


@farms_router.post(
    "", response_model=FarmOut, status_code=status.HTTP_201_CREATED
)
async def create_farm(
    payload: FarmCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> FarmOut:
    return await service.create_farm(db, user=user, payload=payload)


@farms_router.get("/{farm_id}", response_model=FarmOut)
async def get_farm(
    farm_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> FarmOut:
    return await service.get_farm(db, user=user, farm_id=farm_id)


@farms_router.patch("/{farm_id}", response_model=FarmOut)
async def patch_farm(
    farm_id: uuid.UUID,
    payload: FarmPatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> FarmOut:
    return await service.patch_farm(
        db, user=user, farm_id=farm_id, payload=payload
    )


@farms_router.delete("/{farm_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_farm(
    farm_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete_farm(db, user=user, farm_id=farm_id)


__all__ = ["farms_router", "get_farm_service"]
