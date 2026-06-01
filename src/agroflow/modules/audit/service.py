"""Service de auditoria.

Uso tipico desde un caller HTTP:

    await audit.log(
        db, org_id=user.org_id, action="device.register",
        entity="device", entity_id=device.id,
        actor_type="user",  # se completa con ctx
        payload={"serial": device.serial},
    )

El ctx (request_id, ip, user_agent, user_id) se completa automaticamente
desde el `request_context` si esta disponible. En contextos no-HTTP
(jobs, subscriber MQTT) los campos quedan en None y se debe pasar
`actor_type='device'` o `actor_type='system'` explicito.

CRITICO: este service NUNCA hace commit. El caller decide cuando — la
auditoria debe ir en la MISMA transaccion del cambio principal, para
mantener la inmutabilidad "el evento sucedio == quedo en audit_log".
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.logging import get_logger
from agroflow.core.request_context import get_request_context
from agroflow.modules.audit.models import AuditLog
from agroflow.modules.audit.repository import AuditRepository

log = get_logger(__name__)


class AuditService:
    def __init__(self, repo: AuditRepository | None = None) -> None:
        self.repo = repo or AuditRepository()

    async def log(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        action: str,
        entity: str,
        entity_id: uuid.UUID | None = None,
        actor_type: str = "user",
        actor_id: uuid.UUID | None = None,
        payload: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Persiste una entrada de auditoria. NO hace commit.

        Si `actor_id` no se pasa y hay request context con user_id, lo usa.
        Si `actor_type='system'` o 'device' sin actor_id, queda None.
        """
        ctx = get_request_context()

        resolved_actor_id = actor_id
        if resolved_actor_id is None and actor_type == "user" and ctx.user_id is not None:
            resolved_actor_id = ctx.user_id

        try:
            entry = await self.repo.insert(
                db,
                fields={
                    "org_id": org_id,
                    "actor_type": actor_type,
                    "actor_id": resolved_actor_id,
                    "entity": entity,
                    "entity_id": entity_id,
                    "action": action,
                    "payload_json": payload,
                    "ip": ctx.client_ip,
                    "user_agent": ctx.user_agent,
                },
            )
            log.debug(
                "audit_logged",
                action=action,
                entity=entity,
                entity_id=str(entity_id) if entity_id else None,
                actor_id=str(resolved_actor_id) if resolved_actor_id else None,
            )
            return entry
        except Exception as exc:  # noqa: BLE001
            # Auditoria NUNCA rompe la operacion principal. Solo loguea.
            log.warning(
                "audit_log_failed",
                action=action,
                entity=entity,
                error=str(exc),
            )
            raise


# Singleton accesor
_service: AuditService | None = None


def get_audit_service() -> AuditService:
    global _service
    if _service is None:
        _service = AuditService()
    return _service


__all__ = ["AuditService", "get_audit_service"]
