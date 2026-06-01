"""Acceso a datos del modulo `farms`. Capa fina sobre SQLAlchemy."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.farms.models import Farm


class FarmRepository:
    """CRUD plano sobre Farm. La logica de negocio vive en service."""

    async def get_by_id(
        self, db: AsyncSession, *, farm_id: uuid.UUID, org_id: uuid.UUID
    ) -> Farm | None:
        """Lee una finca por id, filtrada por org. Excluye soft-deleted."""
        stmt = select(Farm).where(
            Farm.id == farm_id,
            Farm.org_id == org_id,
            Farm.deleted_at.is_(None),
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_org(
        self, db: AsyncSession, *, org_id: uuid.UUID
    ) -> list[Farm]:
        stmt = (
            select(Farm)
            .where(Farm.org_id == org_id, Farm.deleted_at.is_(None))
            .order_by(Farm.created_at.desc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def create(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        name: str,
        location_lat: float | None = None,
        location_lon: float | None = None,
        area_m2: float | None = None,
        notes: str | None = None,
    ) -> Farm:
        farm = Farm(
            org_id=org_id,
            name=name,
            location_lat=location_lat,
            location_lon=location_lon,
            area_m2=area_m2,
            notes=notes,
        )
        db.add(farm)
        await db.flush()
        return farm

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        farm_id: uuid.UUID,
        org_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> Farm | None:
        if not changes:
            return await self.get_by_id(db, farm_id=farm_id, org_id=org_id)
        changes = {**changes, "updated_at": datetime.now(UTC)}
        await db.execute(
            update(Farm)
            .where(
                Farm.id == farm_id,
                Farm.org_id == org_id,
                Farm.deleted_at.is_(None),
            )
            .values(**changes)
        )
        return await self.get_by_id(db, farm_id=farm_id, org_id=org_id)

    async def soft_delete(
        self, db: AsyncSession, *, farm_id: uuid.UUID, org_id: uuid.UUID
    ) -> bool:
        """Marca deleted_at=now. Idempotente. Devuelve True si afecto fila."""
        now = datetime.now(UTC)
        result = await db.execute(
            update(Farm)
            .where(
                Farm.id == farm_id,
                Farm.org_id == org_id,
                Farm.deleted_at.is_(None),
            )
            .values(deleted_at=now, updated_at=now)
        )
        return result.rowcount > 0


__all__ = ["FarmRepository"]
