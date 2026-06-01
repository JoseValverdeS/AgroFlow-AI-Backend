"""Acceso a datos para Actuator."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import Actuator, Device


class ActuatorRepository:
    async def get_by_id(
        self, db: AsyncSession, *, actuator_id: uuid.UUID, org_id: uuid.UUID
    ) -> Actuator | None:
        """Devuelve actuator si su device pertenece a la org."""
        stmt = (
            select(Actuator)
            .join(Device, Device.id == Actuator.device_id)
            .where(Actuator.id == actuator_id, Device.org_id == org_id)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_device(
        self, db: AsyncSession, *, device_id: uuid.UUID, org_id: uuid.UUID
    ) -> list[Actuator]:
        stmt = (
            select(Actuator)
            .join(Device, Device.id == Actuator.device_id)
            .where(Actuator.device_id == device_id, Device.org_id == org_id)
            .order_by(Actuator.channel)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def list_by_org(
        self, db: AsyncSession, *, org_id: uuid.UUID
    ) -> list[Actuator]:
        stmt = (
            select(Actuator)
            .join(Device, Device.id == Actuator.device_id)
            .where(Device.org_id == org_id)
            .order_by(Actuator.created_at.desc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def create(self, db: AsyncSession, *, fields: dict[str, Any]) -> Actuator:
        actuator = Actuator(**fields)
        db.add(actuator)
        await db.flush()
        return actuator

    async def update_state(
        self,
        db: AsyncSession,
        *,
        actuator_id: uuid.UUID,
        new_state: str,
    ) -> None:
        await db.execute(
            update(Actuator)
            .where(Actuator.id == actuator_id)
            .values(current_state=new_state, updated_at=datetime.now(UTC))
        )

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        actuator_id: uuid.UUID,
        org_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> Actuator | None:
        if not changes:
            return await self.get_by_id(db, actuator_id=actuator_id, org_id=org_id)
        changes = {**changes, "updated_at": datetime.now(UTC)}
        subq = (
            select(Actuator.id)
            .join(Device, Device.id == Actuator.device_id)
            .where(Actuator.id == actuator_id, Device.org_id == org_id)
        )
        await db.execute(
            update(Actuator).where(Actuator.id.in_(subq)).values(**changes)
        )
        return await self.get_by_id(db, actuator_id=actuator_id, org_id=org_id)

    async def hard_delete(
        self, db: AsyncSession, *, actuator_id: uuid.UUID, org_id: uuid.UUID
    ) -> bool:
        subq = (
            select(Actuator.id)
            .join(Device, Device.id == Actuator.device_id)
            .where(Actuator.id == actuator_id, Device.org_id == org_id)
        )
        result = await db.execute(delete(Actuator).where(Actuator.id.in_(subq)))
        return result.rowcount > 0


__all__ = ["ActuatorRepository"]
