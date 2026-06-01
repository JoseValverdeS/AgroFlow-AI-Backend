"""Endpoints REST para device-templates."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.devices.template_schemas import (
    DeviceTemplateCreateIn,
    DeviceTemplateOut,
    DeviceTemplatePatchIn,
)
from agroflow.modules.devices.template_service import DeviceTemplateService


def get_template_service() -> DeviceTemplateService:
    return DeviceTemplateService()


ServiceDep = Annotated[DeviceTemplateService, Depends(get_template_service)]


router = APIRouter(prefix="/v1/device-templates", tags=["device-templates"])


@router.get("", response_model=list[DeviceTemplateOut])
async def list_templates(
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    include_presets: bool = Query(default=True, description="Incluir presets globales"),
) -> list[DeviceTemplateOut]:
    """Lista presets globales + templates custom de la org."""
    return await service.list_templates(
        db, user=user, include_presets=include_presets
    )


@router.post(
    "", response_model=DeviceTemplateOut, status_code=status.HTTP_201_CREATED
)
async def create_template(
    payload: DeviceTemplateCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceTemplateOut:
    return await service.create_template(db, user=user, payload=payload)


@router.get("/{template_id}", response_model=DeviceTemplateOut)
async def get_template(
    template_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceTemplateOut:
    return await service.get_template(db, user=user, template_id=template_id)


@router.patch("/{template_id}", response_model=DeviceTemplateOut)
async def patch_template(
    template_id: uuid.UUID,
    payload: DeviceTemplatePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceTemplateOut:
    return await service.patch_template(
        db, user=user, template_id=template_id, payload=payload
    )


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(
    template_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete_template(db, user=user, template_id=template_id)


__all__ = ["get_template_service", "router"]
