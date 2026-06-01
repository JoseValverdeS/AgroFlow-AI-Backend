"""Logica de negocio para DeviceTemplate."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.devices.models import DeviceTemplate
from agroflow.modules.devices.template_repository import DeviceTemplateRepository
from agroflow.modules.devices.template_schemas import (
    DeviceTemplateCreateIn,
    DeviceTemplateOut,
    DeviceTemplatePatchIn,
)
from agroflow.modules.identity.models import User

log = get_logger(__name__)

# Solo owner/admin pueden crear/editar/borrar templates custom.
_WRITE_ROLES = {"owner", "admin"}


class DeviceTemplateService:
    def __init__(self, repo: DeviceTemplateRepository | None = None) -> None:
        self.repo = repo or DeviceTemplateRepository()

    # ============================================================ READ

    async def list_templates(
        self,
        db: AsyncSession,
        *,
        user: User,
        include_presets: bool = True,
        only_active: bool = True,
    ) -> list[DeviceTemplateOut]:
        items = await self.repo.list_visible(
            db,
            org_id=user.org_id,
            include_presets=include_presets,
            only_active=only_active,
        )
        return [DeviceTemplateOut.model_validate(t) for t in items]

    async def get_template(
        self, db: AsyncSession, *, user: User, template_id: uuid.UUID
    ) -> DeviceTemplateOut:
        tpl = await self._get_or_404(db, user=user, template_id=template_id)
        return DeviceTemplateOut.model_validate(tpl)

    # ============================================================ CREATE

    async def create_template(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: DeviceTemplateCreateIn,
    ) -> DeviceTemplateOut:
        self._ensure_can_write(user)
        fields = payload.model_dump()
        tpl = await self.repo.create_custom(
            db, org_id=user.org_id, fields=fields
        )
        await db.commit()
        log.info(
            "device_template_created",
            template_id=str(tpl.id),
            org_id=str(user.org_id),
        )
        return DeviceTemplateOut.model_validate(tpl)

    # ============================================================ PATCH

    async def patch_template(
        self,
        db: AsyncSession,
        *,
        user: User,
        template_id: uuid.UUID,
        payload: DeviceTemplatePatchIn,
    ) -> DeviceTemplateOut:
        self._ensure_can_write(user)
        tpl = await self._get_or_404(db, user=user, template_id=template_id)
        if tpl.is_preset or tpl.org_id is None:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Los templates preset son read-only.",
            )
        changes = payload.model_dump(exclude_unset=True)
        updated = await self.repo.update_fields(
            db, template_id=template_id, org_id=user.org_id, changes=changes
        )
        await db.commit()
        assert updated is not None
        log.info("device_template_patched", template_id=str(template_id))
        return DeviceTemplateOut.model_validate(updated)

    # ============================================================ DELETE

    async def delete_template(
        self,
        db: AsyncSession,
        *,
        user: User,
        template_id: uuid.UUID,
    ) -> None:
        self._ensure_can_write(user)
        tpl = await self._get_or_404(db, user=user, template_id=template_id)
        if tpl.is_preset or tpl.org_id is None:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Los templates preset no se pueden borrar.",
            )
        deleted = await self.repo.hard_delete(
            db, template_id=template_id, org_id=user.org_id
        )
        await db.commit()
        if deleted:
            log.info("device_template_deleted", template_id=str(template_id))

    # ============================================================ helpers

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, template_id: uuid.UUID
    ) -> DeviceTemplate:
        tpl = await self.repo.get_by_id(
            db, template_id=template_id, org_id=user.org_id
        )
        if tpl is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Plantilla de device no encontrada.",
            )
        return tpl

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite gestionar plantillas custom.",
            )


__all__ = ["DeviceTemplateService"]
