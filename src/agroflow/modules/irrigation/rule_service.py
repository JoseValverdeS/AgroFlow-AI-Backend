"""Logica de negocio de AlertRule (Rule con kind='alert').

Funciones:
- CRUD de reglas `source='user'` por zona.
- `regenerate_system_rules_for_zone()` lee `zones.thresholds_json` y
  reescribe las reglas `source='system'` de esa zona. Lo invoca el
  ZoneService cuando cambian los umbrales (PATCH /v1/zones/{id}).

Mapeo thresholds → reglas system (por cada sensor_type con enabled=true):
  criticalMin → operator=lt, severity=critical, category=<type>_critical_low
  idealMin    → operator=lt, severity=med,      category=<type>_low
  idealMax    → operator=gt, severity=med,      category=<type>_high
  criticalMax → operator=gt, severity=critical, category=<type>_critical_high
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.alerts.engine import get_alert_engine
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.identity.models import User
from agroflow.modules.irrigation.models import Rule
from agroflow.modules.irrigation.rule_repository import RuleRepository
from agroflow.modules.irrigation.rule_schemas import (
    AlertRuleCreateIn,
    AlertRuleOut,
    AlertRulePatchIn,
    AlertRuleSpec,
)

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin", "agronomist"}


def _rule_to_out(rule: Rule) -> AlertRuleOut:
    return AlertRuleOut(
        id=rule.id,
        zone_id=rule.zone_id,
        name=rule.name,
        description=rule.description,
        kind="alert",
        source=rule.source,  # type: ignore[arg-type]
        enabled=rule.enabled,
        priority=rule.priority,
        spec=rule.spec_json or {},
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


# =========================================================== auto-gen


def build_system_rules_from_thresholds(
    zone_id: uuid.UUID, thresholds: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Mapea ThresholdMap → lista de fields para crear reglas system.

    Cada sensor_type con `enabled=true` produce hasta 4 reglas. Si una
    cota no esta seteada en thresholds, se omite (no se crea esa regla).
    """
    if not thresholds:
        return []
    rows: list[dict[str, Any]] = []
    for sensor_type, spec in thresholds.items():
        if not isinstance(spec, dict):
            continue
        if spec.get("enabled") is False:
            continue
        cmin = spec.get("criticalMin")
        imin = spec.get("idealMin")
        imax = spec.get("idealMax")
        cmax = spec.get("criticalMax")

        def _row(
            *,
            threshold: float,
            operator: str,
            severity: str,
            category: str,
            display: str,
            _sensor_type: str = sensor_type,  # bind del loop para B023
        ) -> dict[str, Any]:
            spec_json = {
                "sensor_type": _sensor_type,
                "operator": operator,
                "severity": severity,
                "threshold": float(threshold),
                "category": category,
            }
            return {
                "zone_id": zone_id,
                "name": display,
                "kind": "alert",
                "source": "system",
                "enabled": True,
                "priority": 100,
                "spec_json": spec_json,
                "description": (
                    f"Auto-generada desde thresholds.{_sensor_type}.{operator}"
                ),
            }

        if isinstance(cmin, (int, float)):
            rows.append(_row(
                threshold=cmin, operator="lt", severity="critical",
                category=f"{sensor_type}_critical_low",
                display=f"{sensor_type}: critico bajo (< {cmin})",
            ))
        if isinstance(imin, (int, float)):
            rows.append(_row(
                threshold=imin, operator="lt", severity="med",
                category=f"{sensor_type}_low",
                display=f"{sensor_type}: bajo (< {imin})",
            ))
        if isinstance(imax, (int, float)):
            rows.append(_row(
                threshold=imax, operator="gt", severity="med",
                category=f"{sensor_type}_high",
                display=f"{sensor_type}: alto (> {imax})",
            ))
        if isinstance(cmax, (int, float)):
            rows.append(_row(
                threshold=cmax, operator="gt", severity="critical",
                category=f"{sensor_type}_critical_high",
                display=f"{sensor_type}: critico alto (> {cmax})",
            ))
    return rows


# =========================================================== Service


class RuleService:
    def __init__(self, repo: RuleRepository | None = None) -> None:
        self.repo = repo or RuleRepository()

    # ============================================================ READ

    async def list_by_zone(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
    ) -> list[AlertRuleOut]:
        await self._ensure_zone_visible(db, user=user, zone_id=zone_id)
        rules = await self.repo.list_by_zone(
            db, zone_id=zone_id, org_id=user.org_id, kind="alert"
        )
        return [_rule_to_out(r) for r in rules]

    async def get(
        self, db: AsyncSession, *, user: User, rule_id: uuid.UUID
    ) -> AlertRuleOut:
        rule = await self._get_or_404(db, user=user, rule_id=rule_id)
        return _rule_to_out(rule)

    # ============================================================ CREATE

    async def create(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        payload: AlertRuleCreateIn,
    ) -> AlertRuleOut:
        self._ensure_can_write(user)
        await self._ensure_zone_visible(db, user=user, zone_id=zone_id)

        fields = {
            "zone_id": zone_id,
            "name": payload.name,
            "description": payload.description,
            "kind": "alert",
            "source": "user",
            "enabled": payload.enabled,
            "priority": payload.priority,
            "spec_json": payload.spec.to_dict(),
        }
        rule = await self.repo.create(db, fields=fields)
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert_rule.create",
            entity="rule", entity_id=rule.id,
            actor_type="user", actor_id=user.id,
            payload={
                "zone_id": str(zone_id),
                "name": payload.name,
                "category": payload.spec.category,
            },
        )
        await db.commit()
        get_alert_engine().invalidate_zone(zone_id)
        log.info(
            "alert_rule_created",
            rule_id=str(rule.id),
            zone_id=str(zone_id),
            category=payload.spec.category,
        )
        return _rule_to_out(rule)

    # ============================================================ PATCH

    async def patch(
        self,
        db: AsyncSession,
        *,
        user: User,
        rule_id: uuid.UUID,
        payload: AlertRulePatchIn,
    ) -> AlertRuleOut:
        self._ensure_can_write(user)
        rule = await self._get_or_404(db, user=user, rule_id=rule_id)

        # Las system rules NO se editan a mano (se regeneran via thresholds).
        # Pero permitimos toggle de `enabled` para silenciar puntualmente.
        data = payload.model_dump(exclude_unset=True)
        if rule.source == "system":
            allowed = {"enabled"}
            forbidden = set(data.keys()) - allowed
            if forbidden:
                raise ApiError(
                    status_code=403,
                    code=ErrorCode.PERMISSION_DENIED,
                    message=(
                        "Las reglas auto-generadas solo permiten cambiar "
                        f"'enabled'. Campos prohibidos: {sorted(forbidden)}."
                    ),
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
            # AlertRuleSpec ya valido en pydantic
            spec_obj = AlertRuleSpec.model_validate(data["spec"])
            changes["spec_json"] = spec_obj.to_dict()

        await self.repo.update_fields(db, rule_id=rule_id, changes=changes)
        await db.commit()
        await db.refresh(rule)
        get_alert_engine().invalidate_zone(rule.zone_id)
        log.info(
            "alert_rule_patched",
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
        if rule.source == "system":
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message=(
                    "Las reglas auto-generadas no se borran. Si querés "
                    "silenciarlas usá PATCH enabled=false."
                ),
            )
        await self.repo.soft_delete(db, rule_id=rule_id)
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert_rule.delete",
            entity="rule", entity_id=rule_id,
            actor_type="user", actor_id=user.id,
            payload={"name": rule.name},
        )
        await db.commit()
        get_alert_engine().invalidate_zone(rule.zone_id)
        log.info("alert_rule_deleted", rule_id=str(rule_id))

    # ============================================================ system gen

    async def regenerate_system_rules_for_zone(
        self,
        db: AsyncSession,
        *,
        zone_id: uuid.UUID,
        thresholds: dict[str, Any] | None,
    ) -> int:
        """Borra las reglas system de la zona y recrea desde thresholds.

        NO hace commit. El caller (ZoneService) decide cuando commitear.
        Devuelve la cantidad de reglas creadas.
        """
        removed = await self.repo.soft_delete_system_for_zone(db, zone_id=zone_id)
        rows = build_system_rules_from_thresholds(zone_id, thresholds)
        if rows:
            await self.repo.bulk_create(db, rows=rows)
        get_alert_engine().invalidate_zone(zone_id)
        log.info(
            "system_rules_regenerated",
            zone_id=str(zone_id),
            removed=removed,
            created=len(rows),
        )
        return len(rows)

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
                message="Tu rol no permite modificar reglas de alerta.",
            )


__all__ = ["RuleService", "build_system_rules_from_thresholds"]
