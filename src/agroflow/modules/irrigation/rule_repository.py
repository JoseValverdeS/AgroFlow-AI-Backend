"""Acceso a datos para Rule (con foco en kind='alert')."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.irrigation.models import Rule


class RuleRepository:
    """Repositorio de reglas con filtros multi-tenant via zones→farms→org."""

    # ============================================================ READ

    async def get_by_id(
        self, db: AsyncSession, *, rule_id: uuid.UUID, org_id: uuid.UUID
    ) -> Rule | None:
        stmt = (
            select(Rule)
            .join(Zone, Zone.id == Rule.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Rule.id == rule_id,
                Rule.deleted_at.is_(None),
                Farm.org_id == org_id,
            )
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_zone(
        self,
        db: AsyncSession,
        *,
        zone_id: uuid.UUID,
        org_id: uuid.UUID,
        kind: str | None = None,
        source: str | None = None,
        enabled_only: bool = False,
    ) -> list[Rule]:
        conds = [
            Rule.zone_id == zone_id,
            Rule.deleted_at.is_(None),
            Farm.org_id == org_id,
        ]
        if kind is not None:
            conds.append(Rule.kind == kind)
        if source is not None:
            conds.append(Rule.source == source)
        if enabled_only:
            conds.append(Rule.enabled.is_(True))
        stmt = (
            select(Rule)
            .join(Zone, Zone.id == Rule.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(and_(*conds))
            .order_by(Rule.priority.asc(), Rule.created_at.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def list_active_alert_rules_by_org(
        self, db: AsyncSession, *, org_id: uuid.UUID
    ) -> list[Rule]:
        """Para el motor de alertas: trae todas las reglas activas alert
        de la org (las cachearemos en el subscriber)."""
        stmt = (
            select(Rule)
            .join(Zone, Zone.id == Rule.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(
                Rule.kind == "alert",
                Rule.enabled.is_(True),
                Rule.deleted_at.is_(None),
                Farm.org_id == org_id,
            )
        )
        return list((await db.execute(stmt)).scalars().all())

    # ============================================================ WRITE

    async def create(self, db: AsyncSession, *, fields: dict[str, Any]) -> Rule:
        rule = Rule(**fields)
        db.add(rule)
        await db.flush()
        return rule

    async def bulk_create(
        self, db: AsyncSession, *, rows: list[dict[str, Any]]
    ) -> list[Rule]:
        rules = [Rule(**r) for r in rows]
        db.add_all(rules)
        await db.flush()
        return rules

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        rule_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> None:
        if not changes:
            return
        await db.execute(
            update(Rule).where(Rule.id == rule_id).values(**changes)
        )

    async def soft_delete(
        self, db: AsyncSession, *, rule_id: uuid.UUID
    ) -> None:
        now = datetime.now(UTC)
        await db.execute(
            update(Rule)
            .where(Rule.id == rule_id, Rule.deleted_at.is_(None))
            .values(deleted_at=now)
        )

    async def soft_delete_system_for_zone(
        self, db: AsyncSession, *, zone_id: uuid.UUID
    ) -> int:
        """Borra (soft) las reglas system de una zona. Devuelve cantidad."""
        now = datetime.now(UTC)
        # Primero traemos los IDs para el conteo.
        ids = list((await db.execute(
            select(Rule.id).where(
                Rule.zone_id == zone_id,
                Rule.source == "system",
                Rule.deleted_at.is_(None),
            )
        )).scalars().all())
        if not ids:
            return 0
        await db.execute(
            update(Rule).where(Rule.id.in_(ids)).values(deleted_at=now)
        )
        return len(ids)


__all__ = ["RuleRepository"]
