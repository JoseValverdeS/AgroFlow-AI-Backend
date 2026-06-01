"""Endpoints REST para devices."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.api.rate_limit import rate_limit
from agroflow.modules.devices.schemas import (
    DeviceCredentialsOut,
    DeviceOut,
    DevicePatchIn,
    DeviceRegisterIn,
    DeviceRegisterOut,
    SensorAddIn,
    SensorCreatedOut,
)
from agroflow.modules.devices.service import DeviceService


def get_device_service() -> DeviceService:
    return DeviceService()


ServiceDep = Annotated[DeviceService, Depends(get_device_service)]

router = APIRouter(prefix="/v1/devices", tags=["devices"])


@router.get("", response_model=list[DeviceOut])
async def list_devices(
    user: CurrentUser, db: DbDep, service: ServiceDep
) -> list[DeviceOut]:
    return await service.list_devices(db, user=user)


@router.post(
    "/register",
    response_model=DeviceRegisterOut,
    status_code=status.HTTP_201_CREATED,
)
async def register_device(
    payload: DeviceRegisterIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceRegisterOut:
    """Registra un device nuevo y devuelve credenciales MQTT en claro UNA VEZ."""
    return await service.register(db, user=user, payload=payload)


@router.get("/{device_id}", response_model=DeviceOut)
async def get_device(
    device_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceOut:
    return await service.get_device(db, user=user, device_id=device_id)


@router.patch("/{device_id}", response_model=DeviceOut)
async def patch_device(
    device_id: uuid.UUID,
    payload: DevicePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceOut:
    return await service.patch_device(
        db, user=user, device_id=device_id, payload=payload
    )


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_device(
    device_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete_device(db, user=user, device_id=device_id)


@router.post(
    "/{device_id}/rotate-credentials",
    response_model=DeviceCredentialsOut,
    status_code=status.HTTP_200_OK,
    dependencies=[
        Depends(rate_limit("device_rotate_credentials", limit=3, window_s=300))
    ],
)
async def rotate_device_credentials(
    device_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> DeviceCredentialsOut:
    """Genera nueva contrasena MQTT. Se devuelve en claro UNA SOLA VEZ.

    Rate limit: 3 llamadas / 5 min por usuario (operacion sensible).

    LIMITACION CONOCIDA: el backend rota el hash en DB y devuelve la nueva
    password, pero NO sincroniza el broker Mosquitto (reescritura del
    passwords file + reload). Esa sincronizacion queda como TODO operativo
    (ver `note` en la respuesta y docs/auditoria-2026-05.md): en entornos
    managed como Fly.io el `docker exec ... -HUP` no aplica.
    """
    return await service.rotate_credentials(
        db, user=user, device_id=device_id
    )


@router.post(
    "/{device_id}/sensors",
    response_model=SensorCreatedOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_device_sensor(
    device_id: uuid.UUID,
    payload: SensorAddIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key")
    ] = None,
) -> SensorCreatedOut:
    """Agrega un sensor a un device existente.

    Valida `sensor_type` contra el catalogo y `unit` contra
    `unit_canonical`/`unit_aliases`. Header opcional `Idempotency-Key`.
    """
    return await service.add_sensor(
        db,
        user=user,
        device_id=device_id,
        payload=payload,
        idempotency_key=idempotency_key,
    )


__all__ = ["get_device_service", "router"]
