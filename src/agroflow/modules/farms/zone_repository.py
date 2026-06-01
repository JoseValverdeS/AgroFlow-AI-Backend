"""Acceso a datos para zones."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.farms.models import Farm, Zone


class ZoneRepository:
    async def get_by_id(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID
    ) -> Zone | None:
        """Zone visible si su farm pertenece a la org. JOIN con farms."""
        stmt = (
            select(Zone)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Zone.id == zone_id,
                Zone.deleted_at.is_(None),
                Farm.org_id == org_id,
                Farm.deleted_at.is_(None),
            )
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_farm(
        self, db: AsyncSession, *, farm_id: uuid.UUID, org_id: uuid.UUID
    ) -> list[Zone]:
        stmt = (
            select(Zone)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Zone.farm_id == farm_id,
                Zone.deleted_at.is_(None),
                Farm.org_id == org_id,
                Farm.deleted_at.is_(None),
            )
            .order_by(Zone.created_at.desc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def create(
        self, db: AsyncSession, *, farm_id: uuid.UUID, fields: dict[str, Any]
    ) -> Zone:
        zone = Zone(farm_id=farm_id, **fields)
        db.add(zone)
        await db.flush()
        return zone

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        zone_id: uuid.UUID,
        org_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> Zone | None:
        if not changes:
            return await self.get_by_id(db, zone_id=zone_id, org_id=org_id)
        changes = {**changes, "updated_at": datetime.now(UTC)}
        # Limita el UPDATE a zonas cuya farm pertenece a la org.
        # SQLAlchemy no soporta UPDATE...JOIN portable; usamos subquery.
        subq = (
            select(Zone.id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Zone.id == zone_id,
                Zone.deleted_at.is_(None),
                Farm.org_id == org_id,
                Farm.deleted_at.is_(None),
            )
        )
        await db.execute(update(Zone).where(Zone.id.in_(subq)).values(**changes))
        return await self.get_by_id(db, zone_id=zone_id, org_id=org_id)

    async def soft_delete(
        self, db: AsyncSession, *, zone_id: uuid.UUID, org_id: uuid.UUID
    ) -> bool:
        now = datetime.now(UTC)
        subq = (
            select(Zone.id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Zone.id == zone_id,
                Zone.deleted_at.is_(None),
                Farm.org_id == org_id,
            )
        )
        result = await db.execute(
            update(Zone)
            .where(Zone.id.in_(subq))
            .values(deleted_at=now, updated_at=now)
        )
        return result.rowcount > 0


__all__ = ["ZoneRepository"]
