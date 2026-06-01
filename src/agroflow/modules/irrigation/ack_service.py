"""Procesa mensajes MQTT en `.../state`.

Cuando un actuator publica su estado actual:
  agroflow/<org>/<farm>/<zone>/<actuator>/state
  {"ts": 1747680000, "state": "on", "channel": 0}

el backend:
  1. Actualiza actuators.current_state.
  2. Busca el ultimo Command dispatched de ese actuator dentro de los
     ultimos 5 minutos y lo marca ack.

NOTA: el actuator publica state CON retain=true (segun §9.2 del blueprint).
Eso significa que al reconectar el subscriber, recibe el ultimo state
inmediatamente. Lo tratamos igual: actualizar current_state, pero solo
marcar Command ack si hay uno reciente.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.logging import get_logger
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.devices.actuator_repository import ActuatorRepository
from agroflow.modules.devices.models import Actuator, Device
from agroflow.modules.irrigation.command_repository import CommandRepository
from agroflow.modules.irrigation.models import Command
from agroflow.modules.realtime.events import get_events

log = get_logger(__name__)

_TOPIC_STATE = re.compile(
    r"^agroflow/(?P<org>[0-9a-fA-F-]+)/(?P<farm>[0-9a-fA-F-]+)/"
    r"(?P<zone>[0-9a-fA-F-]+)/(?P<actuator>[0-9a-fA-F-]+)/state$"
)

_VALID_STATES = ("on", "off", "unknown", "fault")
ACK_WINDOW_MIN = 5  # busca Command dispatched en los ultimos 5 min


def _parse_uuid(s: str) -> uuid.UUID | None:
    try:
        if len(s) == 32:
            return uuid.UUID(hex=s)
        return uuid.UUID(s)
    except (ValueError, TypeError):
        return None


class CommandAckService:
    def __init__(
        self,
        actuator_repo: ActuatorRepository | None = None,
        command_repo: CommandRepository | None = None,
    ) -> None:
        self.actuator_repo = actuator_repo or ActuatorRepository()
        self.command_repo = command_repo or CommandRepository()

    async def handle_state(
        self,
        db: AsyncSession,
        *,
        topic: str,
        payload_raw: bytes,
    ) -> None:
        m = _TOPIC_STATE.match(topic)
        if not m:
            log.debug("state_topic_unknown", topic=topic)
            return

        org_id = _parse_uuid(m.group("org"))
        actuator_id = _parse_uuid(m.group("actuator"))
        if org_id is None or actuator_id is None:
            log.warning("state_topic_uuid_invalid", topic=topic)
            return

        # Parse payload JSON
        try:
            data = json.loads(payload_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            log.warning("state_payload_invalid", topic=topic, error=str(exc))
            return

        new_state = data.get("state")
        if new_state not in _VALID_STATES:
            log.warning("state_value_invalid", topic=topic, state=new_state)
            return

        # Resolver actuator + verificar org coherente
        stmt = (
            select(Actuator, Device)
            .join(Device, Device.id == Actuator.device_id)
            .where(Actuator.id == actuator_id)
        )
        row = (await db.execute(stmt)).first()
        if row is None:
            log.warning("state_unknown_actuator", actuator_id=str(actuator_id))
            return
        actuator, device = row
        if device.org_id != org_id:
            log.warning(
                "state_cross_org_rejected",
                topic=topic,
                expected_org=str(device.org_id),
            )
            return

        # 1. Actualizar actuator.current_state
        await self.actuator_repo.update_state(
            db, actuator_id=actuator_id, new_state=new_state
        )

        # 2. Buscar Command reciente dispatched/queued para este actuator
        window_start = datetime.now(UTC) - timedelta(minutes=ACK_WINDOW_MIN)
        cmd_stmt = (
            select(Command)
            .where(
                Command.actuator_id == actuator_id,
                Command.status.in_(("queued", "dispatched")),
                Command.requested_at >= window_start,
            )
            .order_by(desc(Command.requested_at))
            .limit(1)
        )
        cmd = (await db.execute(cmd_stmt)).scalar_one_or_none()

        if cmd is not None:
            await self.command_repo.update_status(
                db, command_id=cmd.id, new_status="ack",
            )
            await get_audit_service().log(
                db, org_id=org_id, action="command.ack",
                entity="command", entity_id=cmd.id,
                actor_type="device", actor_id=actuator.device_id,
                payload={
                    "actuator_id": str(actuator_id),
                    "new_state": new_state,
                },
            )
            log.info(
                "command_acked",
                command_id=str(cmd.id),
                actuator_id=str(actuator_id),
                new_state=new_state,
            )
            # Refrescar para tener ack_at antes de emitir
            await db.refresh(cmd)
            try:
                await get_events().command_state_changed(org_id, cmd, "ack")
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "realtime_command_ack_emit_failed",
                    command_id=str(cmd.id),
                    error=str(exc),
                )
        else:
            log.debug(
                "state_received_no_pending_command",
                actuator_id=str(actuator_id),
                new_state=new_state,
            )

        await db.commit()


__all__ = ["ACK_WINDOW_MIN", "CommandAckService"]
