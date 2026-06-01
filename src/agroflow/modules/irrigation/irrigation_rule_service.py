"""Logica de negocio de IrrigationRule (Rule con kind='irrigation').

Reusa el modelo `Rule` y el `RuleRepository` (kind='irrigation', source='user'
por defecto). Las irrigation rules NO se evaluan en el backend — viven en el
edge (Pi) por la restriccion offline-first. Aqui solo CRUD + tenancy.

Validacion adicional respecto a alert rules:
- `spec.action.actuator_id` debe pertenecer a un actuator de la misma org;
  ademas debe estar asignado a la zona de la regla (mismo `zone_id`).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.devices.models import Actuator, Device
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.identity.models import User
from agroflow.modules.irrigation.irrigation_rule_schemas import (
    IrrigationRuleCreateIn,
    IrrigationRuleOut,
    IrrigationRulePatchIn,
    IrrigationRuleSpec,
)
from agroflow.modules.irrigation.models import Rule
from agroflow.modules.irrigation.rule_repository import RuleRepository

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin", "agronomist"}


def _rule_to_out(rule: Rule) -> IrrigationRuleOut:
    return IrrigationRuleOut(
        id=rule.id,
        zone_id=rule.zone_id,
        name=rule.name,
        description=rule.description,
        kind="irrigation",
        source=rule.source,  # type: ignore[arg-type]
        enabled=rule.enabled,
        priority=rule.priority,
        spec=rule.spec_json or {},
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


class IrrigationRuleService:
    """Administra reglas kind='irrigation' por zona."""

    def __init__(self, repo: RuleRepository | None = None) -> None:
        self.repo = repo or RuleRepository()

    # ============================================================ READ

    async def list_by_zone(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
    ) -> list[IrrigationRuleOut]:
        await self._ensure_zone_visible(db, user=user, zone_id=zone_id)
        rules = await self.repo.list_by_zone(
            db, zone_id=zone_id, org_id=user.org_id, kind="irrigation"
        )
        return [_rule_to_out(r) for r in rules]

    async def get(
        self, db: AsyncSession, *, user: User, rule_id: uuid.UUID
    ) -> IrrigationRuleOut:
        rule = await self._get_or_404(db, user=user, rule_id=rule_id)
        if rule.kind != "irrigation":
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Regla no encontrada.",
            )
        return _rule_to_out(rule)

    # ============================================================ CREATE

    async def create(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        payload: IrrigationRuleCreateIn,
    ) -> IrrigationRuleOut:
        self._ensure_can_write(user)
        await self._ensure_zone_visible(db, user=user, zone_id=zone_id)
        await self._ensure_actuator_belongs_to_zone(
            db,
            user=user,
            zone_id=zone_id,
            actuator_id=payload.spec.action.actuator_id,
        )

        fields = {
            "zone_id": zone_id,
            "name": payload.name,
            "description": payload.description,
            "kind": "irrigation",
            "source": "user",
            "enabled": payload.enabled,
            "priority": payload.priority,
            "spec_json": payload.spec.to_dict(),
        }
        rule = await self.repo.create(db, fields=fields)
        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="irrigation_rule.create",
            entity="rule",
            entity_id=rule.id,
            actor_type="user",
            actor_id=user.id,
            payload={
                "zone_id": str(zone_id),
                "name": payload.name,
                "actuator_id": str(payload.spec.action.actuator_id),
                "trigger_sensor_type": payload.spec.trigger.sensor_type,
            },
        )
        await db.commit()
        log.info(
            "irrigation_rule_created",
            rule_id=str(rule.id),
            zone_id=str(zone_id),
            sensor_type=payload.spec.trigger.sensor_type,
        )
        return _rule_to_out(rule)

    # ============================================================ PATCH

    async def patch(
        self,
        db: AsyncSession,
        *,
        user: User,
        rule_id: uuid.UUID,
        payload: IrrigationRulePatchIn,
    ) -> IrrigationRuleOut:
        self._ensure_can_write(user)
        rule = await self._get_or_404(db, user=user, rule_id=rule_id)
        if rule.kind != "irrigation":
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Regla no encontrada.",
            )

        data = payload.model_dump(exclude_unset=True)

        # Validar actuator si se cambia el spec
        if "spec" in data and data["spec"] is not None:
            spec_obj = IrrigationRuleSpec.model_validate(data["spec"])
            await self._ensure_actuator_belongs_to_zone(
                db,
                user=user,
                zone_id=rule.zone_id,
                actuator_id=spec_obj.action.actuator_id,
            )

        changes: dict[str, Any] = {}
        if "name" in data:
            changes["name"] = data["name"]
        if "description" in data:
            changes["description"] = data["description"]
        if "enabled" in data:
            changes["enabled"] = data["enabled"]
        if "priority" in data:
            changes["priority"] = data["priority"]
        if "spec" in data and data["spec"] is not None:
            spec_obj = IrrigationRuleSpec.model_validate(data["spec"])
            changes["spec_json"] = spec_obj.to_dict()

        await self.repo.update_fields(db, rule_id=rule_id, changes=changes)
        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="irrigation_rule.patch",
            entity="rule",
            entity_id=rule_id,
            actor_type="user",
            actor_id=user.id,
            payload={"changed": list(changes.keys())},
        )
        await db.commit()
        await db.refresh(rule)
        log.info(
            "irrigation_rule_patched",
            rule_id=str(rule_id),
            changed=list(changes.keys()),
        )
        return _rule_to_out(rule)

    # ============================================================ DELETE

    async def delete(
        self, db: AsyncSession, *, user: User, rule_id: uuid.UUID
    ) -> None:
        self._ensure_can_write(user)
        rule = await self._get_or_404(db, user=user, rule_id=rule_id)
        if rule.kind != "irrigation":
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Regla no encontrada.",
            )
        await self.repo.soft_delete(db, rule_id=rule_id)
        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="irrigation_rule.delete",
            entity="rule",
            entity_id=rule_id,
            actor_type="user",
            actor_id=user.id,
            payload={"name": rule.name},
        )
        await db.commit()
        log.info("irrigation_rule_deleted", rule_id=str(rule_id))

    # ============================================================ helpers

    async def _ensure_zone_visible(
        self, db: AsyncSession, *, user: User, zone_id: uuid.UUID
    ) -> Zone:
        stmt = (
            select(Zone)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Zone.id == zone_id,
                Zone.deleted_at.is_(None),
                Farm.org_id == user.org_id,
            )
        )
        zone = (await db.execute(stmt)).scalar_one_or_none()
        if zone is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Parcela no encontrada.",
            )
        return zone

    async def _ensure_actuator_belongs_to_zone(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        actuator_id: uuid.UUID,
    ) -> Actuator:
        """El actuador debe existir, pertenecer a la org del usuario y
        estar asignado a la misma zone_id que la regla."""
        stmt = (
            select(Actuator)
            .join(Device, Device.id == Actuator.device_id)
            .where(
                Actuator.id == actuator_id,
                Device.org_id == user.org_id,
            )
        )
        actuator = (await db.execute(stmt)).scalar_one_or_none()
        if actuator is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Actuator no encontrado.",
            )
        if actuator.zone_id != zone_id:
            raise ApiError(
                status_code=422,
                code=ErrorCode.VALIDATION_FIELD_INVALID,
                message=(
                    "El actuator no pertenece a la zona de la regla. "
                    "Asigna el actuator a la zona primero."
                ),
            )
        return actuator

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, rule_id: uuid.UUID
    ) -> Rule:
        rule = await self.repo.get_by_id(
            db, rule_id=rule_id, org_id=user.org_id
        )
        if rule is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Regla no encontrada.",
            )
        return rule

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite modificar reglas de riego.",
            )


__all__ = ["IrrigationRuleService"]
