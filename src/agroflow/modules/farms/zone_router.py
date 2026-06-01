"""Endpoints REST para zones (parcelas)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.farms.dashboard_schemas import (
    DashboardRange,
    ZoneDashboardOut,
)
from agroflow.modules.farms.dashboard_service import ZoneDashboardService
from agroflow.modules.farms.zone_schemas import (
    ZoneCreateIn,
    ZoneOut,
    ZonePatchIn,
)
from agroflow.modules.farms.zone_service import ZoneService


def get_zone_service() -> ZoneService:
    return ZoneService()


def get_zone_dashboard_service() -> ZoneDashboardService:
    return ZoneDashboardService()


ServiceDep = Annotated[ZoneService, Depends(get_zone_service)]
DashboardServiceDep = Annotated[
    ZoneDashboardService, Depends(get_zone_dashboard_service)
]


# Endpoints anidados a farms: listar y crear por finca.
nested_router = APIRouter(prefix="/v1/farms/{farm_id}/zones", tags=["zones"])


@nested_router.get("", response_model=list[ZoneOut])
async def list_zones_by_farm(
    farm_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> list[ZoneOut]:
    return await service.list_by_farm(db, user=user, farm_id=farm_id)


@nested_router.post(
    "", response_model=ZoneOut, status_code=status.HTTP_201_CREATED
)
async def create_zone(
    farm_id: uuid.UUID,
    payload: ZoneCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ZoneOut:
    return await service.create_zone(
        db, user=user, farm_id=farm_id, payload=payload
    )


# Endpoints planos para detalle/edit/delete.
zones_router = APIRouter(prefix="/v1/zones", tags=["zones"])


@zones_router.get("/{zone_id}", response_model=ZoneOut)
async def get_zone(
    zone_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ZoneOut:
    return await service.get_zone(db, user=user, zone_id=zone_id)


@zones_router.patch("/{zone_id}", response_model=ZoneOut)
async def patch_zone(
    zone_id: uuid.UUID,
    payload: ZonePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> ZoneOut:
    return await service.patch_zone(
        db, user=user, zone_id=zone_id, payload=payload
    )


@zones_router.delete("/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_zone(
    zone_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete_zone(db, user=user, zone_id=zone_id)


@zones_router.get(
    "/{zone_id}/dashboard",
    response_model=ZoneDashboardOut,
    summary="Dashboard agregado de una parcela",
    description=(
        "Devuelve en una sola request todo lo que la app movil necesita para "
        "la pantalla principal de una parcela: metadatos de la zona, ultima "
        "lectura por sensor con su estado contra umbrales (`threshold_status`), "
        "agregados de la ventana `range`, estado actual de actuadores, alertas "
        "abiertas y ultimas ejecuciones de regla. El payload va en snake_case. "
        "404 si la zona no existe o pertenece a otra organizacion."
    ),
)
async def get_zone_dashboard(
    zone_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    dashboard: DashboardServiceDep,
    range_: Annotated[DashboardRange, Query(alias="range")] = "24h",
) -> ZoneDashboardOut:
    return await dashboard.get(
        db, user=user, zone_id=zone_id, range_=range_
    )


__all__ = [
    "get_zone_dashboard_service",
    "get_zone_service",
    "nested_router",
    "zones_router",
]
