"""Endpoints REST para Alert."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.alerts.schemas import (
    AlertOut,
    AlertSeverity,
    AlertStatus,
    SnoozeIn,
)
from agroflow.modules.alerts.service import AlertService


def get_alert_service() -> AlertService:
    return AlertService()


ServiceDep = Annotated[AlertService, Depends(get_alert_service)]


router = APIRouter(prefix="/v1/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertOut])
async def list_alerts(
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
    zone_id: Annotated[uuid.UUID | None, Query(alias="zoneId")] = None,
    status: Annotated[AlertStatus | None, Query()] = None,
    severity: Annotated[AlertSeverity | None, Query()] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AlertOut]:
    return await service.list_filtered(
        db,
        user=user,
        zone_id=zone_id,
        status=status,
        severity=severity,
        since=since,
        until=until,
        limit=limit,
    )


@router.get("/{alert_id}", response_model=AlertOut)
async def get_alert(
    alert_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertOut:
    return await service.get(db, user=user, alert_id=alert_id)


@router.post("/{alert_id}/ack", response_model=AlertOut)
async def ack_alert(
    alert_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertOut:
    return await service.ack(db, user=user, alert_id=alert_id)


@router.post("/{alert_id}/resolve", response_model=AlertOut)
async def resolve_alert(
    alert_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertOut:
    return await service.resolve(db, user=user, alert_id=alert_id)


@router.post("/{alert_id}/snooze", response_model=AlertOut)
async def snooze_alert(
    alert_id: uuid.UUID,
    payload: SnoozeIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertOut:
    return await service.snooze(
        db, user=user, alert_id=alert_id, payload=payload
    )


@router.post("/{alert_id}/reopen", response_model=AlertOut)
async def reopen_alert(
    alert_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertOut:
    return await service.reopen(db, user=user, alert_id=alert_id)


__all__ = ["get_alert_service", "router"]
