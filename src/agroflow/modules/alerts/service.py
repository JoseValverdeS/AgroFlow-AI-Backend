"""Logica de Alert: listar y transicionar estados.

Estados:
  open → acked → resolved
  open → resolved (directo)
  resolved → open (reopen)

Snooze:
  - Set snoozed_until = now + Nh. NO cambia status. El engine usa
    snoozed_until para suprimir nuevas alertas de la misma categoria.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.core.metrics import alerts_state_transitions_total
from agroflow.modules.alerts.models import Alert
from agroflow.modules.alerts.repository import AlertRepository
from agroflow.modules.alerts.schemas import AlertOut, SnoozeIn
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.identity.models import User
from agroflow.modules.realtime.events import get_events

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin", "agronomist", "operator"}


def _alert_to_out(a: Alert) -> AlertOut:
    return AlertOut(
        id=a.id,
        zone_id=a.zone_id,
        rule_id=a.rule_id,
        severity=a.severity,  # type: ignore[arg-type]
        category=a.category,
        message=a.message,
        payload_json=a.payload_json,
        status=a.status,  # type: ignore[arg-type]
        ack_at=a.ack_at,
        ack_by=a.ack_by,
        resolved_at=a.resolved_at,
        resolved_by=a.resolved_by,
        snoozed_until=a.snoozed_until,
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


class AlertService:
    def __init__(self, repo: AlertRepository | None = None) -> None:
        self.repo = repo or AlertRepository()

    # ============================================================ READ

    async def get(
        self, db: AsyncSession, *, user: User, alert_id: uuid.UUID
    ) -> AlertOut:
        a = await self._get_or_404(db, user=user, alert_id=alert_id)
        return _alert_to_out(a)

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID | None = None,
        status: str | None = None,
        severity: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[AlertOut]:
        items = await self.repo.list_filtered(
            db,
            org_id=user.org_id,
            zone_id=zone_id,
            status=status,
            severity=severity,
            since=since,
            until=until,
            limit=limit,
        )
        return [_alert_to_out(a) for a in items]

    # ============================================================ ACK

    async def ack(
        self, db: AsyncSession, *, user: User, alert_id: uuid.UUID
    ) -> AlertOut:
        self._ensure_can_write(user)
        a = await self._get_or_404(db, user=user, alert_id=alert_id)
        if a.status == "resolved":
            raise ApiError(
                status_code=409, code=ErrorCode.CONFLICT,
                message="No se puede ack una alerta ya resuelta.",
            )
        if a.status == "acked":
            return _alert_to_out(a)
        now = datetime.now(UTC)
        await self.repo.update_state(
            db, alert_id=alert_id,
            changes={"status": "acked", "ack_at": now, "ack_by": user.id},
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert.ack",
            entity="alert", entity_id=alert_id,
            actor_type="user", actor_id=user.id,
            payload={"severity": a.severity, "category": a.category},
        )
        await db.commit()
        a.status = "acked"
        a.ack_at = now
        a.ack_by = user.id
        log.info("alert_acked", alert_id=str(alert_id), by=str(user.id))
        await self._emit_state(user, a, "acked")
        return _alert_to_out(a)

    # ============================================================ RESOLVE

    async def resolve(
        self, db: AsyncSession, *, user: User, alert_id: uuid.UUID
    ) -> AlertOut:
        self._ensure_can_write(user)
        a = await self._get_or_404(db, user=user, alert_id=alert_id)
        if a.status == "resolved":
            return _alert_to_out(a)
        now = datetime.now(UTC)
        await self.repo.update_state(
            db, alert_id=alert_id,
            changes={
                "status": "resolved",
                "resolved_at": now,
                "resolved_by": user.id,
            },
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert.resolve",
            entity="alert", entity_id=alert_id,
            actor_type="user", actor_id=user.id,
            payload={"severity": a.severity, "category": a.category},
        )
        await db.commit()
        a.status = "resolved"
        a.resolved_at = now
        a.resolved_by = user.id
        log.info("alert_resolved", alert_id=str(alert_id), by=str(user.id))
        await self._emit_state(user, a, "resolved")
        return _alert_to_out(a)

    # ============================================================ SNOOZE

    async def snooze(
        self,
        db: AsyncSession,
        *,
        user: User,
        alert_id: uuid.UUID,
        payload: SnoozeIn,
    ) -> AlertOut:
        self._ensure_can_write(user)
        a = await self._get_or_404(db, user=user, alert_id=alert_id)
        if a.status == "resolved":
            raise ApiError(
                status_code=409, code=ErrorCode.CONFLICT,
                message="No se puede snooze una alerta resuelta.",
            )
        until = datetime.now(UTC) + timedelta(hours=payload.hours)
        await self.repo.update_state(
            db, alert_id=alert_id,
            changes={"snoozed_until": until},
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert.snooze",
            entity="alert", entity_id=alert_id,
            actor_type="user", actor_id=user.id,
            payload={"hours": payload.hours, "until": until.isoformat()},
        )
        await db.commit()
        a.snoozed_until = until
        log.info(
            "alert_snoozed",
            alert_id=str(alert_id),
            until=until.isoformat(),
            hours=payload.hours,
        )
        await self._emit_state(user, a, "snoozed")
        return _alert_to_out(a)

    # ============================================================ REOPEN

    async def reopen(
        self, db: AsyncSession, *, user: User, alert_id: uuid.UUID
    ) -> AlertOut:
        self._ensure_can_write(user)
        a = await self._get_or_404(db, user=user, alert_id=alert_id)
        if a.status == "open":
            return _alert_to_out(a)
        await self.repo.update_state(
            db, alert_id=alert_id,
            changes={
                "status": "open",
                "ack_at": None,
                "ack_by": None,
                "resolved_at": None,
                "resolved_by": None,
            },
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="alert.reopen",
            entity="alert", entity_id=alert_id,
            actor_type="user", actor_id=user.id,
        )
        await db.commit()
        a.status = "open"
        a.ack_at = None
        a.ack_by = None
        a.resolved_at = None
        a.resolved_by = None
        log.info("alert_reopened", alert_id=str(alert_id), by=str(user.id))
        await self._emit_state(user, a, "reopened")
        return _alert_to_out(a)

    # ============================================================ helpers

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, alert_id: uuid.UUID
    ) -> Alert:
        a = await self.repo.get_by_id(
            db, alert_id=alert_id, org_id=user.org_id
        )
        if a is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Alerta no encontrada.",
            )
        return a

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite gestionar alertas.",
            )

    async def _emit_state(self, user: User, alert: Alert, state: str) -> None:
        # Metricas: contar transicion (best-effort, no afecta logica).
        try:
            alerts_state_transitions_total.labels(
                from_state="open", to_state=state,
            ).inc()
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "metric_inc_failed",
                metric="alerts_state_transitions_total",
                state=state,
                error=str(exc),
            )
        try:
            await get_events().alert_state_changed(user.org_id, alert, state)
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "realtime_alert_state_emit_failed",
                alert_id=str(alert.id),
                state=state,
                error=str(exc),
            )


__all__ = ["AlertService"]
