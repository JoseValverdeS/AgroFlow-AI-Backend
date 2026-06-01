"""Logica de negocio para Actuator."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.devices.actuator_repository import ActuatorRepository
from agroflow.modules.devices.actuator_schemas import (
    ActuatorCreateIn,
    ActuatorOut,
    ActuatorPatchIn,
)
from agroflow.modules.devices.models import Actuator
from agroflow.modules.devices.repository import DeviceRepository
from agroflow.modules.farms.zone_repository import ZoneRepository
from agroflow.modules.identity.models import User

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin", "agronomist"}


class ActuatorService:
    def __init__(
        self,
        repo: ActuatorRepository | None = None,
        device_repo: DeviceRepository | None = None,
        zone_repo: ZoneRepository | None = None,
    ) -> None:
        self.repo = repo or ActuatorRepository()
        self.device_repo = device_repo or DeviceRepository()
        self.zone_repo = zone_repo or ZoneRepository()

    async def list_by_device(
        self, db: AsyncSession, *, user: User, device_id: uuid.UUID
    ) -> list[ActuatorOut]:
        # Valido device pertenece a org
        device = await self.device_repo.get_by_id(
            db, device_id=device_id, org_id=user.org_id
        )
        if device is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Device no encontrado.",
            )
        items = await self.repo.list_by_device(
            db, device_id=device_id, org_id=user.org_id
        )
        return [ActuatorOut.model_validate(a) for a in items]

    async def get(
        self, db: AsyncSession, *, user: User, actuator_id: uuid.UUID
    ) -> ActuatorOut:
        a = await self._get_or_404(db, user=user, actuator_id=actuator_id)
        return ActuatorOut.model_validate(a)

    async def create(
        self, db: AsyncSession, *, user: User, payload: ActuatorCreateIn
    ) -> ActuatorOut:
        self._ensure_can_write(user)
        # device debe ser de la org
        device = await self.device_repo.get_by_id(
            db, device_id=payload.device_id, org_id=user.org_id
        )
        if device is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Device no encontrado.",
            )
        # zone (si va) debe ser de la org
        if payload.zone_id is not None:
            zone = await self.zone_repo.get_by_id(
                db, zone_id=payload.zone_id, org_id=user.org_id
            )
            if zone is None:
                raise ApiError(
                    status_code=404, code=ErrorCode.NOT_FOUND,
                    message="Zona no encontrada.",
                )
        a = await self.repo.create(db, fields={
            "device_id": payload.device_id,
            "actuator_type": payload.actuator_type,
            "name": payload.name,
            "channel": payload.channel,
            "zone_id": payload.zone_id,
            "notes": payload.notes,
        })
        await db.commit()
        log.info("actuator_created", actuator_id=str(a.id))
        return ActuatorOut.model_validate(a)

    async def patch(
        self,
        db: AsyncSession,
        *,
        user: User,
        actuator_id: uuid.UUID,
        payload: ActuatorPatchIn,
    ) -> ActuatorOut:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, actuator_id=actuator_id)
        changes = payload.model_dump(exclude_unset=True)
        a = await self.repo.update_fields(
            db, actuator_id=actuator_id, org_id=user.org_id, changes=changes
        )
        await db.commit()
        assert a is not None
        return ActuatorOut.model_validate(a)

    async def delete(
        self, db: AsyncSession, *, user: User, actuator_id: uuid.UUID
    ) -> None:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, actuator_id=actuator_id)
        await self.repo.hard_delete(
            db, actuator_id=actuator_id, org_id=user.org_id
        )
        await db.commit()

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, actuator_id: uuid.UUID
    ) -> Actuator:
        a = await self.repo.get_by_id(
            db, actuator_id=actuator_id, org_id=user.org_id
        )
        if a is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Actuator no encontrado.",
            )
        return a

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite gestionar actuators.",
            )


__all__ = ["ActuatorService"]
