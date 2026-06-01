"""Logica de Commands: persistir + publicar a MQTT.

Patron: `service.run_command()`
  1. Validar permisos (rol + multi-tenant).
  2. Idempotency: si vino Idempotency-Key y ya existe un Command con esa
     key, devolverlo sin duplicar.
  3. Validar duracion vs constraints del actuator.
  4. Persistir Command(status=queued).
  5. Publicar a MQTT QoS 1 a `agroflow/<org>/<farm>/<zone>/<act>/command`.
  6. Si publish OK: marcar dispatched. Si falla: marcar failed con razon.
  7. Devolver CommandOut.

El ack llega despues por subscriber (tópico `.../state`) — eso lo
maneja el subscriber, no este service.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.core.metrics import commands_total
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.devices.actuator_repository import ActuatorRepository
from agroflow.modules.devices.models import Actuator, Device
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.identity.models import User
from agroflow.modules.irrigation.command_repository import CommandRepository
from agroflow.modules.irrigation.command_schemas import (
    CommandCancelOut,
    CommandOut,
    IrrigationRunIn,
)
from agroflow.modules.irrigation.models import Command
from agroflow.modules.realtime.events import get_events
from agroflow.modules.telemetry.publisher import MQTTPublisher, get_publisher

log = get_logger(__name__)

_RUN_ROLES = {"owner", "admin", "operator"}  # agronomist NO ejecuta comandos manuales


def _cmd_topic(org_id: uuid.UUID, farm_id: uuid.UUID, zone_id: uuid.UUID, actuator_id: uuid.UUID) -> str:
    return f"agroflow/{org_id.hex}/{farm_id.hex}/{zone_id.hex}/{actuator_id.hex}/command"


def _cmd_to_out(cmd: Command) -> CommandOut:
    return CommandOut(
        id=cmd.id,
        zone_id=cmd.zone_id,
        actuator_id=cmd.actuator_id,
        actor_user_id=cmd.actor_user_id,
        source=cmd.source,  # type: ignore[arg-type]
        action=cmd.action,  # type: ignore[arg-type]
        duration_s=cmd.duration_s,
        status=cmd.status,  # type: ignore[arg-type]
        requested_at=cmd.requested_at,
        dispatched_at=cmd.dispatched_at,
        ack_at=cmd.ack_at,
        error=cmd.error,
    )


class CommandService:
    def __init__(
        self,
        repo: CommandRepository | None = None,
        actuator_repo: ActuatorRepository | None = None,
        publisher: MQTTPublisher | None = None,
    ) -> None:
        self.repo = repo or CommandRepository()
        self.actuator_repo = actuator_repo or ActuatorRepository()
        self.publisher = publisher or get_publisher()

    # =============================================== run_irrigation

    async def run_irrigation(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: IrrigationRunIn,
        idempotency_key: str | None = None,
    ) -> CommandOut:
        return await self._run_command(
            db,
            user=user,
            zone_id=payload.zone_id,
            actuator_id=payload.actuator_id,
            action=payload.action,
            duration_s=payload.duration_s,
            idempotency_key=idempotency_key,
            source="manual",
        )

    # =============================================== READ

    async def get(
        self, db: AsyncSession, *, user: User, command_id: uuid.UUID
    ) -> CommandOut:
        cmd = await self.repo.get_by_id(
            db, command_id=command_id, org_id=user.org_id
        )
        if cmd is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Comando no encontrado.",
            )
        return _cmd_to_out(cmd)

    async def list_by_zone(
        self, db: AsyncSession, *, user: User, zone_id: uuid.UUID
    ) -> list[CommandOut]:
        items = await self.repo.list_by_zone(
            db, zone_id=zone_id, org_id=user.org_id
        )
        return [_cmd_to_out(c) for c in items]

    # =============================================== CANCEL

    async def cancel(
        self,
        db: AsyncSession,
        *,
        user: User,
        command_id: uuid.UUID,
        reason: str | None = None,
    ) -> CommandCancelOut:
        """Cancela un comando en estado queued/dispatched.

        Reglas:
          - Solo se cancela si esta en `queued` o `dispatched` (sin ack todavia).
          - Si ya esta en estado terminal (ack/failed/expired/cancelled), 409
            con codigo `command.not_cancellable`.
          - El edge puede haber recibido el comando ya si fue publicado a
            MQTT; la cancelacion deja la fila como `cancelled` para reflejar
            la intencion del usuario y el audit log.

        NOTA de diseño: NO se publica un mensaje de cancelacion a MQTT (ver
        docs/auditoria-2026-05.md y notas-pre-hardware.md). Se emite solo el
        evento realtime interno. Publicar al broker queda como mejora futura
        para evitar acoplar el endpoint a la disponibilidad del broker.
        """
        if user.role not in _RUN_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite cancelar comandos.",
            )
        cmd = await self.repo.get_by_id(
            db, command_id=command_id, org_id=user.org_id
        )
        if cmd is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Comando no encontrado.",
            )
        previous_status = cmd.status
        if previous_status not in ("queued", "dispatched"):
            raise ApiError(
                status_code=409,
                code=ErrorCode.COMMAND_NOT_CANCELLABLE,
                message=(
                    f"El comando ya esta en estado terminal "
                    f"'{previous_status}' y no puede cancelarse."
                ),
            )

        now = datetime.now(UTC)
        await self.repo.mark_cancelled(
            db,
            command_id=cmd.id,
            when=now,
            cancelled_by=user.id,
            reason=reason,
        )
        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="command.cancel",
            entity="command",
            entity_id=cmd.id,
            actor_type="user",
            actor_id=user.id,
            payload={
                "previous_status": previous_status,
                "actuator_id": str(cmd.actuator_id),
                "reason": reason,
            },
        )
        await db.commit()
        await db.refresh(cmd)
        log.info(
            "command_cancelled",
            command_id=str(cmd.id),
            previous_status=previous_status,
        )
        await self._emit(user.org_id, cmd, "cancelled")
        return CommandCancelOut(
            command_id=cmd.id,
            status=cmd.status,
            cancelled_at=cmd.cancelled_at,
            cancelled_by=cmd.cancelled_by,
            reason=cmd.cancellation_reason,
        )

    # =============================================== internals

    async def _run_command(
        self,
        db: AsyncSession,
        *,
        user: User,
        zone_id: uuid.UUID,
        actuator_id: uuid.UUID,
        action: str,
        duration_s: int | None,
        idempotency_key: str | None,
        source: str,
    ) -> CommandOut:
        if user.role not in _RUN_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite ejecutar comandos.",
            )

        # Idempotencia
        if idempotency_key:
            existing = await self.repo.find_by_idempotency_key(
                db, org_id=user.org_id, idempotency_key=idempotency_key
            )
            if existing is not None:
                return _cmd_to_out(existing)

        # Validar actuator + obtener device + farm
        a_row = await db.execute(
            select(Actuator, Device, Zone, Farm)
            .join(Device, Device.id == Actuator.device_id)
            .outerjoin(Zone, Zone.id == Actuator.zone_id)
            .outerjoin(Farm, Farm.id == Zone.farm_id)
            .where(Actuator.id == actuator_id, Device.org_id == user.org_id)
        )
        row = a_row.first()
        if row is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Actuator no encontrado.",
            )
        actuator, device, _a_zone, _a_farm = row

        if actuator.current_state == "fault":
            raise ApiError(
                status_code=409, code=ErrorCode.COMMAND_ACTUATOR_BUSY,
                message="Actuator en estado fault; resolver antes de comandar.",
            )

        # Validar zone pertenece a la org
        z_row = (
            await db.execute(
                select(Zone, Farm).join(Farm, Farm.id == Zone.farm_id)
                .where(Zone.id == zone_id, Farm.org_id == user.org_id)
            )
        ).first()
        if z_row is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Zona no encontrada.",
            )
        zone, farm = z_row

        # Validar duration vs action
        if action == "pulse" and duration_s is None:
            raise ApiError(
                status_code=422, code=ErrorCode.VALIDATION_FIELD_INVALID,
                message="action=pulse requiere duration_s.",
            )

        # Persistir Command queued
        now = datetime.now(UTC)
        cmd_fields: dict[str, Any] = {
            "zone_id": zone_id,
            "actuator_id": actuator_id,
            "actor_user_id": user.id,
            "source": source,
            "action": action,
            "duration_s": duration_s,
            "requested_at": now,
            "status": "queued",
            "idempotency_key": idempotency_key,
        }
        cmd = await self.repo.create(db, fields=cmd_fields)
        await get_audit_service().log(
            db, org_id=user.org_id, action="command.run",
            entity="command", entity_id=cmd.id,
            actor_type="user", actor_id=user.id,
            payload={
                "actuator_id": str(actuator_id),
                "zone_id": str(zone_id),
                "action": action,
                "duration_s": duration_s,
                "source": source,
            },
        )
        await db.commit()
        log.info(
            "command_persisted",
            command_id=str(cmd.id),
            action=action,
            actuator_id=str(actuator_id),
        )
        await self._emit(user.org_id, cmd, "queued")

        # Publicar MQTT QoS 1
        topic = _cmd_topic(user.org_id, farm.id, zone.id, actuator.id)
        payload = {
            "cmd_id": cmd.id.hex,
            "ts": int(now.timestamp()),
            "action": action,
            "duration_s": duration_s,
            "actor": {"type": "user", "id": str(user.id)},
        }
        ok = await self.publisher.publish(topic, payload, qos=1)
        if ok:
            await self.repo.update_status(
                db, command_id=cmd.id, new_status="dispatched", when=now
            )
            await db.commit()
            cmd.status = "dispatched"
            cmd.dispatched_at = now
            log.info("command_dispatched", command_id=str(cmd.id), topic=topic)
            await self._emit(user.org_id, cmd, "dispatched")
        else:
            await self.repo.update_status(
                db, command_id=cmd.id, new_status="failed",
                when=now, error="mqtt_publish_failed",
            )
            await db.commit()
            cmd.status = "failed"
            cmd.error = "mqtt_publish_failed"
            log.warning("command_publish_failed", command_id=str(cmd.id))
            await self._emit(user.org_id, cmd, "failed")

        return _cmd_to_out(cmd)

    async def _emit(
        self, org_id: uuid.UUID, cmd: Command, state: str
    ) -> None:
        try:
            commands_total.labels(status=state).inc()
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "metric_inc_failed",
                metric="commands_total",
                state=state,
                error=str(exc),
            )
        try:
            await get_events().command_state_changed(org_id, cmd, state)
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "realtime_command_emit_failed",
                command_id=str(cmd.id),
                state=state,
                error=str(exc),
            )


__all__ = ["CommandService"]
