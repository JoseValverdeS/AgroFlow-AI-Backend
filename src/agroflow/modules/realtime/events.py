"""Publicador de eventos de dominio (alerts/commands/readings) a MQTT.

Topic: `agroflow/<orgHex>/events/<entity>`
  - entity = "alerts"   -> alta o transicion de estado de un Alert
  - entity = "commands" -> alta o transicion de estado de un Command
  - entity = "readings" -> snapshot de una nueva lectura

Diseno:
- Best-effort: si el publisher no esta conectado, se loguea y se sigue.
  NUNCA bloquea la operacion principal (alta de alerta, ack de comando, etc).
- Payload JSON con un envelope minimo:
    {
        "type": "alert.created" | "alert.acked" | ...,
        "ts": <epoch>,
        "data": { ... }
    }
- Los clientes (frontend) se suscriben con su orgHex y filtran por type.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from agroflow.core.logging import get_logger
from agroflow.modules.alerts.models import Alert
from agroflow.modules.irrigation.models import Command
from agroflow.modules.telemetry.publisher import MQTTPublisher, get_publisher

log = get_logger(__name__)


def _topic(org_id: uuid.UUID, entity: str) -> str:
    return f"agroflow/{org_id.hex}/events/{entity}"


def _alert_payload(a: Alert) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "zoneId": str(a.zone_id),
        "ruleId": str(a.rule_id) if a.rule_id else None,
        "severity": a.severity,
        "category": a.category,
        "message": a.message,
        "status": a.status,
        "ackAt": a.ack_at.isoformat() if a.ack_at else None,
        "resolvedAt": a.resolved_at.isoformat() if a.resolved_at else None,
        "snoozedUntil": a.snoozed_until.isoformat() if a.snoozed_until else None,
        "createdAt": a.created_at.isoformat() if a.created_at else None,
    }


def _command_payload(c: Command) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "zoneId": str(c.zone_id),
        "actuatorId": str(c.actuator_id),
        "source": c.source,
        "action": c.action,
        "durationS": c.duration_s,
        "status": c.status,
        "requestedAt": c.requested_at.isoformat() if c.requested_at else None,
        "dispatchedAt": c.dispatched_at.isoformat() if c.dispatched_at else None,
        "ackAt": c.ack_at.isoformat() if c.ack_at else None,
        "error": c.error,
    }


class RealtimeEvents:
    """Fachada sobre el publisher para emitir eventos de dominio."""

    def __init__(self, publisher: MQTTPublisher | None = None) -> None:
        self.publisher = publisher or get_publisher()

    async def _emit(
        self,
        *,
        org_id: uuid.UUID,
        entity: str,
        event_type: str,
        data: dict[str, Any],
    ) -> None:
        envelope = {
            "type": event_type,
            "ts": int(time.time()),
            "data": data,
        }
        ok = await self.publisher.publish(
            _topic(org_id, entity), envelope, qos=0, retain=False
        )
        if not ok:
            log.debug(
                "realtime_publish_skipped",
                entity=entity,
                event_type=event_type,
            )

    # ============================================================ ALERTS

    async def alert_created(self, org_id: uuid.UUID, alert: Alert) -> None:
        await self._emit(
            org_id=org_id, entity="alerts",
            event_type="alert.created",
            data=_alert_payload(alert),
        )

    async def alert_state_changed(
        self,
        org_id: uuid.UUID,
        alert: Alert,
        new_state: str,
    ) -> None:
        await self._emit(
            org_id=org_id, entity="alerts",
            event_type=f"alert.{new_state}",
            data=_alert_payload(alert),
        )

    # ============================================================ COMMANDS

    async def command_state_changed(
        self,
        org_id: uuid.UUID,
        command: Command,
        new_state: str,
    ) -> None:
        await self._emit(
            org_id=org_id, entity="commands",
            event_type=f"command.{new_state}",
            data=_command_payload(command),
        )

    # ============================================================ READINGS

    async def reading_created(
        self,
        *,
        org_id: uuid.UUID,
        zone_id: uuid.UUID,
        sensor_id: uuid.UUID,
        sensor_type: str,
        value: float | None,
        ts_epoch: int,
        quality: int,
    ) -> None:
        await self._emit(
            org_id=org_id, entity="readings",
            event_type="reading.created",
            data={
                "zoneId": str(zone_id),
                "sensorId": str(sensor_id),
                "sensorType": sensor_type,
                "value": value,
                "ts": ts_epoch,
                "quality": quality,
            },
        )


_events: RealtimeEvents | None = None


def get_events() -> RealtimeEvents:
    global _events
    if _events is None:
        _events = RealtimeEvents()
    return _events


__all__ = ["RealtimeEvents", "get_events"]
