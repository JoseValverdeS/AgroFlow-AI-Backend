"""Endpoint REST de solo lectura: GET /v1/audit-logs.

Solo accesible para roles `owner` y `admin` — la auditoria es sensible.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from agroflow.api.deps import CurrentUser, DbDep, require_role
from agroflow.modules.audit.repository import AuditRepository
from agroflow.modules.audit.schemas import AuditLogOut

router = APIRouter(prefix="/v1/audit-logs", tags=["audit"])

_admin_dep = require_role("owner", "admin")


def get_audit_repository() -> AuditRepository:
    return AuditRepository()


RepoDep = Annotated[AuditRepository, Depends(get_audit_repository)]


@router.get(
    "",
    response_model=list[AuditLogOut],
    dependencies=[Depends(_admin_dep)],
)
async def list_audit_logs(
    user: CurrentUser,
    db: DbDep,
    repo: RepoDep,
    entity: Annotated[str | None, Query()] = None,
    entity_id: Annotated[uuid.UUID | None, Query(alias="entityId")] = None,
    action: Annotated[str | None, Query()] = None,
    actor_id: Annotated[uuid.UUID | None, Query(alias="actorId")] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditLogOut]:
    items = await repo.list_filtered(
        db,
        org_id=user.org_id,
        actor_id=actor_id,
        entity=entity,
        entity_id=entity_id,
        action=action,
        since=since,
        until=until,
        limit=limit,
    )
    return [AuditLogOut.model_validate(i) for i in items]


__all__ = ["router"]
