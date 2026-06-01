"""Acceso a datos para AuditLog (append-only)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.audit.models import AuditLog


class AuditRepository:

    async def insert(self, db: AsyncSession, *, fields: dict[str, Any]) -> AuditLog:
        entry = AuditLog(**fields)
        db.add(entry)
        await db.flush()
        return entry

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        actor_id: uuid.UUID | None = None,
        entity: str | None = None,
        entity_id: uuid.UUID | None = None,
        action: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[AuditLog]:
        conds = [AuditLog.org_id == org_id]
        if actor_id is not None:
            conds.append(AuditLog.actor_id == actor_id)
        if entity is not None:
            conds.append(AuditLog.entity == entity)
        if entity_id is not None:
            conds.append(AuditLog.entity_id == entity_id)
        if action is not None:
            conds.append(AuditLog.action == action)
        if since is not None:
            conds.append(AuditLog.ts >= since)
        if until is not None:
            conds.append(AuditLog.ts <= until)
        stmt = (
            select(AuditLog)
            .where(and_(*conds))
            .order_by(desc(AuditLog.ts))
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())


__all__ = ["AuditRepository"]
