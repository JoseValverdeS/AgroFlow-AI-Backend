"""Acceso a datos para Alert."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.alerts.models import Alert
from agroflow.modules.farms.models import Farm, Zone


class AlertRepository:

    async def get_by_id(
        self, db: AsyncSession, *, alert_id: uuid.UUID, org_id: uuid.UUID
    ) -> Alert | None:
        stmt = (
            select(Alert)
            .join(Zone, Zone.id == Alert.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Alert.id == alert_id, Farm.org_id == org_id)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        zone_id: uuid.UUID | None = None,
        status: str | None = None,
        severity: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[Alert]:
        conds = [Farm.org_id == org_id]
        if zone_id is not None:
            conds.append(Alert.zone_id == zone_id)
        if status is not None:
            conds.append(Alert.status == status)
        if severity is not None:
            conds.append(Alert.severity == severity)
        if since is not None:
            conds.append(Alert.created_at >= since)
        if until is not None:
            conds.append(Alert.created_at <= until)
        stmt = (
            select(Alert)
            .join(Zone, Zone.id == Alert.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(and_(*conds))
            .order_by(desc(Alert.created_at))
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def find_recent_for_category(
        self,
        db: AsyncSession,
        *,
        zone_id: uuid.UUID,
        category: str,
        within: timedelta = timedelta(hours=6),
    ) -> Alert | None:
        """Devuelve la alerta mas reciente (no resuelta) para esa categoria."""
        cutoff = datetime.now(UTC) - within
        stmt = (
            select(Alert)
            .where(
                Alert.zone_id == zone_id,
                Alert.category == category,
                Alert.created_at >= cutoff,
            )
            .order_by(desc(Alert.created_at))
            .limit(1)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def create(
        self, db: AsyncSession, *, fields: dict[str, Any]
    ) -> Alert:
        alert = Alert(**fields)
        db.add(alert)
        await db.flush()
        return alert

    async def update_state(
        self,
        db: AsyncSession,
        *,
        alert_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> None:
        changes = {**changes, "updated_at": datetime.now(UTC)}
        await db.execute(
            update(Alert).where(Alert.id == alert_id).values(**changes)
        )


__all__ = ["AlertRepository"]
