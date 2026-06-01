"""Acceso a datos para DeviceTemplate."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import DeviceTemplate


class DeviceTemplateRepository:
    async def get_by_id(
        self,
        db: AsyncSession,
        *,
        template_id: uuid.UUID,
        org_id: uuid.UUID,
    ) -> DeviceTemplate | None:
        """Devuelve preset global (org_id NULL) o template propio de la org."""
        stmt = select(DeviceTemplate).where(
            DeviceTemplate.id == template_id,
            or_(
                DeviceTemplate.org_id.is_(None),
                DeviceTemplate.org_id == org_id,
            ),
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_visible(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        include_presets: bool = True,
        only_active: bool = True,
    ) -> list[DeviceTemplate]:
        clause = or_(DeviceTemplate.org_id == org_id)
        if include_presets:
            clause = or_(DeviceTemplate.org_id.is_(None), DeviceTemplate.org_id == org_id)
        stmt = select(DeviceTemplate).where(clause).order_by(
            DeviceTemplate.vendor, DeviceTemplate.model_code
        )
        if only_active:
            stmt = stmt.where(DeviceTemplate.is_active.is_(True))
        return list((await db.execute(stmt)).scalars().all())

    async def create_custom(
        self, db: AsyncSession, *, org_id: uuid.UUID, fields: dict[str, Any]
    ) -> DeviceTemplate:
        tpl = DeviceTemplate(org_id=org_id, is_preset=False, **fields)
        db.add(tpl)
        await db.flush()
        return tpl

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        template_id: uuid.UUID,
        org_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> DeviceTemplate | None:
        if not changes:
            return await self.get_by_id(db, template_id=template_id, org_id=org_id)
        changes = {**changes, "updated_at": datetime.now(UTC)}
        # Solo afecta a templates de la propia org (los presets son read-only).
        await db.execute(
            update(DeviceTemplate)
            .where(
                DeviceTemplate.id == template_id,
                DeviceTemplate.org_id == org_id,
            )
            .values(**changes)
        )
        return await self.get_by_id(db, template_id=template_id, org_id=org_id)

    async def hard_delete(
        self, db: AsyncSession, *, template_id: uuid.UUID, org_id: uuid.UUID
    ) -> bool:
        from sqlalchemy import delete
        result = await db.execute(
            delete(DeviceTemplate).where(
                DeviceTemplate.id == template_id,
                DeviceTemplate.org_id == org_id,
            )
        )
        return result.rowcount > 0


__all__ = ["DeviceTemplateRepository"]
