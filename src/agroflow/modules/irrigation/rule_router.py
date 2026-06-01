"""Endpoints REST para AlertRule (Rule con kind='alert')."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.irrigation.rule_schemas import (
    AlertRuleCreateIn,
    AlertRuleOut,
    AlertRulePatchIn,
)
from agroflow.modules.irrigation.rule_service import RuleService


def get_rule_service() -> RuleService:
    return RuleService()


ServiceDep = Annotated[RuleService, Depends(get_rule_service)]


# ----------------------------------------------------------------- Nested
# GET / POST anclados a la zona.
nested_router = APIRouter(
    prefix="/v1/zones/{zone_id}/alert-rules",
    tags=["alert-rules"],
)


@nested_router.get("", response_model=list[AlertRuleOut])
async def list_alert_rules(
    zone_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> list[AlertRuleOut]:
    return await service.list_by_zone(db, user=user, zone_id=zone_id)


@nested_router.post(
    "",
    response_model=AlertRuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_alert_rule(
    zone_id: uuid.UUID,
    payload: AlertRuleCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertRuleOut:
    return await service.create(
        db, user=user, zone_id=zone_id, payload=payload
    )


# ----------------------------------------------------------------- Plain
# GET / PATCH / DELETE individuales por rule_id.
router = APIRouter(prefix="/v1/alert-rules", tags=["alert-rules"])


@router.get("/{rule_id}", response_model=AlertRuleOut)
async def get_alert_rule(
    rule_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertRuleOut:
    return await service.get(db, user=user, rule_id=rule_id)


@router.patch("/{rule_id}", response_model=AlertRuleOut)
async def patch_alert_rule(
    rule_id: uuid.UUID,
    payload: AlertRulePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> AlertRuleOut:
    return await service.patch(
        db, user=user, rule_id=rule_id, payload=payload
    )


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete(db, user=user, rule_id=rule_id)


__all__ = ["get_rule_service", "nested_router", "router"]
