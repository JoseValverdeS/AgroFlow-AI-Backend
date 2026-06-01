"""Endpoints REST para IrrigationRule (Rule con kind='irrigation').

CRUD de reglas de riego automatico. La evaluacion vive en el edge (Pi),
el backend solo guarda las definiciones (offline-first por diseno).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.modules.irrigation.irrigation_rule_schemas import (
    IrrigationRuleCreateIn,
    IrrigationRuleOut,
    IrrigationRulePatchIn,
)
from agroflow.modules.irrigation.irrigation_rule_service import (
    IrrigationRuleService,
)


def get_irrigation_rule_service() -> IrrigationRuleService:
    return IrrigationRuleService()


ServiceDep = Annotated[
    IrrigationRuleService, Depends(get_irrigation_rule_service)
]


# ---------------------------------------------------------------- Nested
# GET / POST anclados a la zona.
nested_router = APIRouter(
    prefix="/v1/zones/{zone_id}/irrigation-rules",
    tags=["irrigation-rules"],
)


@nested_router.get("", response_model=list[IrrigationRuleOut])
async def list_irrigation_rules(
    zone_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> list[IrrigationRuleOut]:
    return await service.list_by_zone(db, user=user, zone_id=zone_id)


@nested_router.post(
    "",
    response_model=IrrigationRuleOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_irrigation_rule(
    zone_id: uuid.UUID,
    payload: IrrigationRuleCreateIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> IrrigationRuleOut:
    return await service.create(
        db, user=user, zone_id=zone_id, payload=payload
    )


# ---------------------------------------------------------------- Plain
router = APIRouter(prefix="/v1/irrigation-rules", tags=["irrigation-rules"])


@router.get("/{rule_id}", response_model=IrrigationRuleOut)
async def get_irrigation_rule(
    rule_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> IrrigationRuleOut:
    return await service.get(db, user=user, rule_id=rule_id)


@router.patch("/{rule_id}", response_model=IrrigationRuleOut)
async def patch_irrigation_rule(
    rule_id: uuid.UUID,
    payload: IrrigationRulePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> IrrigationRuleOut:
    return await service.patch(
        db, user=user, rule_id=rule_id, payload=payload
    )


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_irrigation_rule(
    rule_id: uuid.UUID,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> None:
    await service.delete(db, user=user, rule_id=rule_id)


__all__ = ["get_irrigation_rule_service", "nested_router", "router"]
