"""Logica de negocio para zones."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.farms.repository import FarmRepository
from agroflow.modules.farms.zone_repository import ZoneRepository
from agroflow.modules.farms.zone_schemas import (
    ZoneCreateIn,
    ZoneOut,
    ZonePatchIn,
)
from agroflow.modules.identity.models import User
from agroflow.modules.irrigation.rule_service import RuleService

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin", "agronomist"}


def _thresholds_valid(thresholds: dict | None) -> bool:
    """Sanity check del ThresholdMap: criticalMin <= idealMin <= idealMax <= criticalMax."""
    if thresholds is None:
        return True
    for spec in thresholds.values():
        if not isinstance(spec, dict):
            return False
        cmin = spec.get("criticalMin")
        imin = spec.get("idealMin")
        imax = spec.get("idealMax")
        cmax = spec.get("criticalMax")
        seq = [v for v in (cmin, imin, imax, cmax) if v is not None]
        if any(not isinstance(v, (int, float)) for v in seq):
            return False
        if seq != sorted(seq):
            return False
    return True


def _to_dimensions_json(payload_dims) -> dict | None:
    if payload_dims is None:
        return None
    return payload_dims.model_dump(exclude_none=True)


class ZoneService:
    def __init__(
        self,
        repo: ZoneRepository | None = None,
        farm_repo: FarmRepository | None = None,
        rule_service: RuleService | None = None,
    ) -> None:
        self.repo = repo or ZoneRepository()
        self.farm_repo = farm_repo or FarmRepository()
        self.rule_service = rule_service or RuleService()

    # ============================================================ READ

    async def list_by_farm(
        self, db: AsyncSession, *, user: User, farm_id: uuid.UUID
    ) -> list[ZoneOut]:
        await self._ensure_farm_visible(db, user=user, farm_id=farm_id)
        zones = await self.repo.list_by_farm(
            db, farm_id=farm_id, org_id=user.org_id
        )
        return [ZoneOut.model_validate(z) for z in zones]

    async def get_zone(
        self, db: AsyncSession, *, user: User, zone_id: uuid.UUID
    ) -> ZoneOut:
        zone = await self._get_or_404(db, user=user, zone_id=zone_id)
        return ZoneOut.model_validate(zone)

    # ============================================================ CREATE

    async def create_zone(
        self,
        db: AsyncSession,
        *,
        user: User,
        farm_id: uuid.UUID,
        payload: ZoneCreateIn,
    ) -> ZoneOut:
        self._ensure_can_write(user)
        await self._ensure_farm_visible(db, user=user, farm_id=farm_id)

        if not _thresholds_valid(payload.thresholds):
            raise ApiError(
                status_code=422,
                code=ErrorCode.VALIDATION_FIELD_INVALID,
                message=(
                    "thresholds invalido: por cada metrica "
                    "criticalMin <= idealMin <= idealMax <= criticalMax."
                ),
            )

        fields = {
            "name": payload.name,
            "crop_type": payload.crop_type,
            "crop_variety": payload.crop_variety,
            "area_m2": payload.area_m2,
            "plant_count": payload.plant_count,
            "planting_date": payload.planting_date,
            "status": payload.status,
            "dimensions_json": _to_dimensions_json(payload.dimensions),
            "thresholds_json": payload.thresholds,
            "notes": payload.notes,
        }
        zone = await self.repo.create(db, farm_id=farm_id, fields=fields)
        # Generar reglas system si vino thresholds_json en el alta
        if payload.thresholds:
            await self.rule_service.regenerate_system_rules_for_zone(
                db, zone_id=zone.id, thresholds=payload.thresholds
            )
        await db.commit()
        log.info("zone_created", zone_id=str(zone.id), farm_id=str(farm_id))
        return ZoneOut.model_validate(zone)

    # ============================================================ PATCH

    async def patch_zone(  # noqa: C901
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        payload: ZonePatchIn,
    ) -> ZoneOut:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, zone_id=zone_id)

        data = payload.model_dump(exclude_unset=True)

        if "thresholds" in data and not _thresholds_valid(data["thresholds"]):
            raise ApiError(
                status_code=422,
                code=ErrorCode.VALIDATION_FIELD_INVALID,
                message=(
                    "thresholds invalido: por cada metrica "
                    "criticalMin <= idealMin <= idealMax <= criticalMax."
                ),
            )

        # Renombres a columnas DB
        changes: dict = {}
        if "name" in data:
            changes["name"] = data["name"]
        if "crop_type" in data:
            changes["crop_type"] = data["crop_type"]
        if "crop_variety" in data:
            changes["crop_variety"] = data["crop_variety"]
        if "area_m2" in data:
            changes["area_m2"] = data["area_m2"]
        if "plant_count" in data:
            changes["plant_count"] = data["plant_count"]
        if "planting_date" in data:
            changes["planting_date"] = data["planting_date"]
        if "status" in data:
            changes["status"] = data["status"]
        if "dimensions" in data:
            dims = data["dimensions"]
            changes["dimensions_json"] = (
                dims if isinstance(dims, dict) else _to_dimensions_json(payload.dimensions)
            )
        if "thresholds" in data:
            changes["thresholds_json"] = data["thresholds"]
        if "notes" in data:
            changes["notes"] = data["notes"]

        zone = await self.repo.update_fields(
            db, zone_id=zone_id, org_id=user.org_id, changes=changes
        )
        # Si cambiaron los umbrales, regenerar reglas system (puede ser None
        # para limpiar todas las reglas auto-generadas).
        if "thresholds_json" in changes:
            await self.rule_service.regenerate_system_rules_for_zone(
                db,
                zone_id=zone_id,
                thresholds=changes["thresholds_json"],
            )
        await db.commit()
        log.info("zone_patched", zone_id=str(zone_id), changed=list(changes.keys()))
        assert zone is not None
        return ZoneOut.model_validate(zone)

    # ============================================================ DELETE

    async def delete_zone(
        self, db: AsyncSession, *, user: User, zone_id: uuid.UUID
    ) -> None:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, zone_id=zone_id)
        deleted = await self.repo.soft_delete(
            db, zone_id=zone_id, org_id=user.org_id
        )
        await db.commit()
        if deleted:
            log.info("zone_deleted", zone_id=str(zone_id))

    # ============================================================ helpers

    async def _ensure_farm_visible(
        self, db: AsyncSession, *, user: User, farm_id: uuid.UUID
    ) -> Farm:
        farm = await self.farm_repo.get_by_id(
            db, farm_id=farm_id, org_id=user.org_id
        )
        if farm is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Finca no encontrada.",
            )
        return farm

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, zone_id: uuid.UUID
    ) -> Zone:
        zone = await self.repo.get_by_id(db, zone_id=zone_id, org_id=user.org_id)
        if zone is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Parcela no encontrada.",
            )
        return zone

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite modificar parcelas.",
            )


__all__ = ["ZoneService"]
