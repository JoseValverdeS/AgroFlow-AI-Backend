"""Logica de negocio del modulo `farms`.

- Verifica permisos (rol del User).
- Garantiza que toda operacion respete el org_id del JWT.
- Commits explicitos al final de cada operacion mutadora.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.farms.models import Farm
from agroflow.modules.farms.repository import FarmRepository
from agroflow.modules.farms.schemas import FarmCreateIn, FarmOut, FarmPatchIn
from agroflow.modules.identity.models import User

log = get_logger(__name__)

# Roles autorizados para mutar (crear / editar / borrar fincas).
_WRITE_ROLES = {"owner", "admin", "agronomist"}


class FarmService:
    def __init__(self, repo: FarmRepository | None = None) -> None:
        self.repo = repo or FarmRepository()

    # ============================================================== READ

    async def list_farms(self, db: AsyncSession, *, user: User) -> list[FarmOut]:
        farms = await self.repo.list_by_org(db, org_id=user.org_id)
        return [FarmOut.model_validate(f) for f in farms]

    async def get_farm(
        self, db: AsyncSession, *, user: User, farm_id: uuid.UUID
    ) -> FarmOut:
        farm = await self._get_or_404(db, user=user, farm_id=farm_id)
        return FarmOut.model_validate(farm)

    # ============================================================== CREATE

    async def create_farm(
        self, db: AsyncSession, *, user: User, payload: FarmCreateIn
    ) -> FarmOut:
        self._ensure_can_write(user)
        farm = await self.repo.create(
            db,
            org_id=user.org_id,
            name=payload.name,
            location_lat=payload.location_lat,
            location_lon=payload.location_lon,
            area_m2=payload.area_m2,
            notes=payload.notes,
        )
        await db.commit()
        log.info("farm_created", farm_id=str(farm.id), org_id=str(user.org_id))
        return FarmOut.model_validate(farm)

    # ============================================================== PATCH

    async def patch_farm(
        self,
        db: AsyncSession,
        *,
        user: User,
        farm_id: uuid.UUID,
        payload: FarmPatchIn,
    ) -> FarmOut:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, farm_id=farm_id)
        changes = payload.model_dump(exclude_unset=True)
        farm = await self.repo.update_fields(
            db, farm_id=farm_id, org_id=user.org_id, changes=changes
        )
        await db.commit()
        log.info("farm_patched", farm_id=str(farm_id), changed=list(changes.keys()))
        # Despues del commit reload garantiza valores actualizados.
        assert farm is not None
        return FarmOut.model_validate(farm)

    # ============================================================== DELETE

    async def delete_farm(
        self, db: AsyncSession, *, user: User, farm_id: uuid.UUID
    ) -> None:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, farm_id=farm_id)
        deleted = await self.repo.soft_delete(
            db, farm_id=farm_id, org_id=user.org_id
        )
        await db.commit()
        if deleted:
            log.info("farm_deleted", farm_id=str(farm_id))

    # ============================================================== helpers

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, farm_id: uuid.UUID
    ) -> Farm:
        farm = await self.repo.get_by_id(db, farm_id=farm_id, org_id=user.org_id)
        if farm is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Finca no encontrada.",
            )
        return farm

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite modificar fincas.",
            )


__all__ = ["FarmService"]
