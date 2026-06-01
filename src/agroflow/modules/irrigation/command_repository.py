"""Acceso a datos para Command."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.irrigation.models import Command


class CommandRepository:

    async def get_by_id(
        self, db: AsyncSession, *, command_id: uuid.UUID, org_id: uuid.UUID
    ) -> Command | None:
        stmt = (
            select(Command)
            .join(Zone, Zone.id == Command.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Command.id == command_id, Farm.org_id == org_id)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_zone(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID,
        limit: int = 50,
    ) -> list[Command]:
        stmt = (
            select(Command)
            .join(Zone, Zone.id == Command.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Command.zone_id == zone_id, Farm.org_id == org_id)
            .order_by(Command.requested_at.desc())
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def find_by_idempotency_key(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        idempotency_key: str,
    ) -> Command | None:
        stmt = (
            select(Command)
            .join(Zone, Zone.id == Command.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Command.idempotency_key == idempotency_key,
                Farm.org_id == org_id,
            )
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def create(
        self, db: AsyncSession, *, fields: dict[str, Any]
    ) -> Command:
        cmd = Command(**fields)
        db.add(cmd)
        await db.flush()
        return cmd

    async def update_status(
        self,
        db: AsyncSession,
        *,
        command_id: uuid.UUID,
        new_status: str,
        when: datetime | None = None,
        error: str | None = None,
    ) -> None:
        when = when or datetime.now(UTC)
        changes: dict[str, Any] = {"status": new_status}
        if new_status == "dispatched":
            changes["dispatched_at"] = when
        elif new_status in ("ack", "failed", "expired", "cancelled"):
            changes["ack_at"] = when
        if error is not None:
            changes["error"] = error
        await db.execute(
            update(Command).where(Command.id == command_id).values(**changes)
        )

    async def mark_cancelled(
        self,
        db: AsyncSession,
        *,
        command_id: uuid.UUID,
        when: datetime,
        cancelled_by: uuid.UUID,
        reason: str | None,
    ) -> None:
        """Marca un comando como cancelled con auditoria de quien/por que."""
        await db.execute(
            update(Command)
            .where(Command.id == command_id)
            .values(
                status="cancelled",
                cancelled_at=when,
                cancelled_by=cancelled_by,
                cancellation_reason=reason,
            )
        )

    async def expire_old_dispatched(
        self,
        db: AsyncSession,
        *,
        older_than: datetime,
    ) -> list[uuid.UUID]:
        """Marca como expired los commands en queued/dispatched mas viejos
        que `older_than`. Devuelve los IDs afectados (para realtime)."""
        stmt = select(Command.id).where(
            Command.status.in_(("queued", "dispatched")),
            Command.requested_at < older_than,
        )
        ids = list((await db.execute(stmt)).scalars().all())
        if not ids:
            return []
        await db.execute(
            update(Command)
            .where(Command.id.in_(ids))
            .values(status="expired", ack_at=datetime.now(UTC))
        )
        return ids


__all__ = ["CommandRepository"]
