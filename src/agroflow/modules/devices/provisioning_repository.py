"""Acceso a datos para ProvisionedDevice."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.provisioning_models import ProvisionedDevice


class ProvisioningRepository:

    async def find_by_code(
        self, db: AsyncSession, *, claim_code: str
    ) -> ProvisionedDevice | None:
        stmt = select(ProvisionedDevice).where(
            ProvisionedDevice.claim_code == claim_code
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_batch(
        self, db: AsyncSession, *, batch_id: uuid.UUID
    ) -> list[ProvisionedDevice]:
        stmt = (
            select(ProvisionedDevice)
            .where(ProvisionedDevice.batch_id == batch_id)
            .order_by(ProvisionedDevice.created_at.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def bulk_create(
        self, db: AsyncSession, *, rows: list[dict[str, Any]]
    ) -> list[ProvisionedDevice]:
        objs = [ProvisionedDevice(**r) for r in rows]
        db.add_all(objs)
        await db.flush()
        return objs

    async def mark_claimed(
        self,
        db: AsyncSession,
        *,
        provisioned_id: uuid.UUID,
        user_id: uuid.UUID,
        org_id: uuid.UUID,
        device_id: uuid.UUID,
    ) -> None:
        now = datetime.now(UTC)
        await db.execute(
            update(ProvisionedDevice)
            .where(ProvisionedDevice.id == provisioned_id)
            .values(
                status="claimed",
                claimed_at=now,
                claimed_by_user_id=user_id,
                claimed_by_org_id=org_id,
                device_id=device_id,
            )
        )


__all__ = ["ProvisioningRepository"]
