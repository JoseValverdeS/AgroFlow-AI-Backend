"""Motor de alertas: evalua reglas alert contra cada reading y crea Alert.

Diseno:
- Stateless. Se invoca desde TelemetryService.handle_reading despues de
  persistir la lectura.
- Cachea reglas por zona en memoria del proceso por `_RULE_CACHE_TTL_S`
  segundos. Cuando alguien crea/edita/borra una regla via CRUD, las
  reglas se refrescan automaticamente cuando expire el TTL (o si
  externamente alguien llama `invalidate_zone()`).
- Dedup por (zone_id, category) dentro de una ventana de 6h: si ya hay
  alerta no-resuelta para esa categoria, no crea otra.
- Respeta snooze: si la ultima alerta para (zone, category) tiene
  `snoozed_until` futuro, no crea nada.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.logging import get_logger
from agroflow.core.metrics import alerts_created_total
from agroflow.modules.alerts.models import Alert
from agroflow.modules.alerts.repository import AlertRepository
from agroflow.modules.devices.models import Sensor
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.irrigation.models import Rule
from agroflow.modules.realtime.events import get_events

log = get_logger(__name__)


_RULE_CACHE_TTL_S = 30.0


def _eval_condition(value: float, spec: dict[str, Any]) -> bool:
    """Aplica el operador. Devuelve True si la regla "matcha"."""
    op = spec.get("operator")
    if op in ("lt", "gt", "lte", "gte"):
        t = spec.get("threshold")
        if t is None:
            return False
        if op == "lt": return value < t
        if op == "gt": return value > t
        if op == "lte": return value <= t
        if op == "gte": return value >= t
    if op == "outside":
        lo = spec.get("min")
        hi = spec.get("max")
        if lo is None or hi is None:
            return False
        return value < lo or value > hi
    return False


class AlertEngine:
    """Evalua reglas activas y crea alerts con dedup."""

    def __init__(self, alert_repo: AlertRepository | None = None) -> None:
        self.alert_repo = alert_repo or AlertRepository()
        # cache[zone_id] = (timestamp_loaded, [rules])
        self._zone_rules_cache: dict[uuid.UUID, tuple[float, list[Rule]]] = {}

    def invalidate_zone(self, zone_id: uuid.UUID) -> None:
        self._zone_rules_cache.pop(zone_id, None)

    async def evaluate_reading(
        self,
        db: AsyncSession,
        *,
        sensor: Sensor,
        value: float,
        ts: datetime,
    ) -> list[Alert]:
        """Evalua todas las reglas alert activas para esa zona+sensor_type.

        Devuelve la lista de Alert nuevas creadas (puede ser []).
        """
        rules = await self._rules_for_zone(db, zone_id=sensor.zone_id)
        if not rules:
            return []

        sensor_type = sensor.sensor_type
        created: list[Alert] = []
        now = datetime.now(UTC)

        for rule in rules:
            spec = rule.spec_json or {}
            if spec.get("sensor_type") != sensor_type:
                continue
            if not _eval_condition(value, spec):
                continue

            category = spec.get("category", f"{sensor_type}_alert")
            severity = spec.get("severity", "med")

            # Dedup: ¿hay alerta reciente para esta categoria?
            existing = await self.alert_repo.find_recent_for_category(
                db, zone_id=sensor.zone_id, category=category
            )
            if existing is not None:
                # snooze activo → no crear
                if existing.snoozed_until is not None and existing.snoozed_until > now:
                    log.debug(
                        "alert_suppressed_snooze",
                        rule_id=str(rule.id),
                        category=category,
                        snoozed_until=existing.snoozed_until.isoformat(),
                    )
                    continue
                # alerta abierta o ack → no crear duplicado
                if existing.status in ("open", "acked"):
                    log.debug(
                        "alert_suppressed_dedup",
                        rule_id=str(rule.id),
                        category=category,
                        existing=str(existing.id),
                    )
                    continue
                # si esta resolved y se vuelve a disparar, creamos una nueva

            # Crear alert
            message = self._build_message(spec=spec, value=value, sensor_type=sensor_type)
            alert = await self.alert_repo.create(
                db,
                fields={
                    "zone_id": sensor.zone_id,
                    "rule_id": rule.id,
                    "severity": severity,
                    "category": category,
                    "message": message,
                    "payload_json": {
                        "sensor_id": str(sensor.id),
                        "sensor_type": sensor_type,
                        "value": value,
                        "ts": int(ts.timestamp()),
                        "rule_spec": spec,
                    },
                    "status": "open",
                },
            )
            created.append(alert)
            alerts_created_total.labels(severity=severity).inc()
            log.info(
                "alert_created",
                alert_id=str(alert.id),
                rule_id=str(rule.id),
                category=category,
                severity=severity,
                value=value,
            )

        # Realtime: publicar tras crear (best-effort, fuera de transaccion DB)
        if created:
            org_id = await self._resolve_org_id(db, zone_id=sensor.zone_id)
            if org_id is not None:
                events = get_events()
                for a in created:
                    try:
                        await events.alert_created(org_id, a)
                    except Exception as exc:  # noqa: BLE001
                        log.warning(
                            "realtime_alert_emit_failed",
                            alert_id=str(a.id),
                            error=str(exc),
                        )

        return created

    async def _resolve_org_id(
        self, db: AsyncSession, *, zone_id: uuid.UUID
    ) -> uuid.UUID | None:
        stmt = (
            select(Farm.org_id)
            .join(Zone, Zone.farm_id == Farm.id)
            .where(Zone.id == zone_id)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    # ================================================== internals

    @staticmethod
    def _build_message(*, spec: dict[str, Any], value: float, sensor_type: str) -> str:
        op = spec.get("operator")
        if op == "outside":
            return (
                f"{sensor_type}={value:.2f} fuera de rango "
                f"[{spec.get('min')}, {spec.get('max')}]"
            )
        t = spec.get("threshold")
        op_text = {"lt": "<", "gt": ">", "lte": "<=", "gte": ">="}.get(op or "", op or "")
        return f"{sensor_type}={value:.2f} {op_text} {t}"

    async def _rules_for_zone(
        self, db: AsyncSession, *, zone_id: uuid.UUID
    ) -> list[Rule]:
        cached = self._zone_rules_cache.get(zone_id)
        now = time.monotonic()
        if cached is not None and (now - cached[0]) < _RULE_CACHE_TTL_S:
            return cached[1]
        stmt = (
            select(Rule)
            .where(
                Rule.zone_id == zone_id,
                Rule.kind == "alert",
                Rule.enabled.is_(True),
                Rule.deleted_at.is_(None),
            )
            .order_by(Rule.priority.asc())
        )
        rules = list((await db.execute(stmt)).scalars().all())
        self._zone_rules_cache[zone_id] = (now, rules)
        return rules


# Singleton
_engine: AlertEngine | None = None


def get_alert_engine() -> AlertEngine:
    global _engine
    if _engine is None:
        _engine = AlertEngine()
    return _engine


__all__ = ["AlertEngine", "get_alert_engine"]
