"""Endpoints REST para commands."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.irrigation.command_schemas import (
    CommandCancelIn,
    CommandCancelOut,
    CommandOut,
    IrrigationRunIn,
)
from agroflow.modules.irrigation.command_service import CommandService


def get_command_service() -> CommandService:
    return CommandService()


ServiceDep = Annotated[CommandService, Depends(get_command_service)]


router = APIRouter(prefix="/v1/commands", tags=["commands"])


@router.post(
    "/irrigation/run",
    response_model=CommandOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_irrigation(
    payload: IrrigationRunIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CommandOut:
    """Dispara un comando de riego sobre un actuator de la zona.

    Devuelve 202 con el `commandId`. El estado se actualiza
    asincronamente (`dispatched → ack` cuando el actuator responde).
    """
    return await service.run_irrigation(
        db, user=user, payload=payload, idempotency_key=idempotency_key
    )


@router.get("/{command_id}", response_model=CommandOut)
async def get_command(
    command_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> CommandOut:
    return await service.get(db, user=user, command_id=command_id)


@router.get("", response_model=list[CommandOut])
async def list_by_zone(
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    zone_id: Annotated[uuid.UUID, Query()],
) -> list[CommandOut]:
    return await service.list_by_zone(db, user=user, zone_id=zone_id)


@router.delete("/{command_id}", response_model=CommandCancelOut)
async def cancel_command(
    command_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    payload: CommandCancelIn | None = None,
) -> CommandCancelOut:
    """Cancela un comando en estado queued/dispatched.

    Body opcional `{"reason": "..."}`. Devuelve 200 con el detalle de la
    cancelacion (status=cancelled, cancelled_at, cancelled_by, reason).
    Si el comando ya esta en estado terminal (ack/failed/expired/cancelled),
    responde 409 con codigo `command.not_cancellable`. Roles: owner/admin/operator.
    """
    return await service.cancel(
        db,
        user=user,
        command_id=command_id,
        reason=payload.reason if payload else None,
    )


__all__ = ["get_command_service", "router"]
