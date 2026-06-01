"""Lógica de procesamiento de mensajes MQTT entrantes.

Único punto donde:
- se parsea cada payload con Pydantic,
- se resuelve el sensor por id,
- se aplica quality_flag por anomalias,
- se calcula VPD on-write cuando llega T+HR del mismo device,
- se persiste a telemetry_readings.

NO maneja el cliente MQTT (eso vive en subscriber.py). Es 100% testeable
sin broker real.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.logging import get_logger
from agroflow.core.metrics import (
    mqtt_messages_processed_total,
    telemetry_readings_persisted_total,
)
from agroflow.modules.alerts.engine import AlertEngine, get_alert_engine
from agroflow.modules.devices.models import SensorType
from agroflow.modules.realtime.events import get_events
from agroflow.modules.telemetry.derivations import derive_vpd
from agroflow.modules.telemetry.repository import TelemetryRepository
from agroflow.modules.telemetry.schemas import HeartbeatIn, ReadingIn

log = get_logger(__name__)


# Quality flag bitmask (alineado con docs/data-model-spec.md §7.6).
Q_OK = 0
Q_NO_TIME_SYNC = 2
Q_SPAM = 4
Q_OUT_OF_RANGE = 8
Q_SCHEMA_VIOLATION = 16
Q_SYNTHETIC = 32

# UUID hex (32 chars) o con guiones.
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{32,36}$")

# Topics:
#   agroflow/<orgId>/<farmId>/<zoneId>/<sensorId>/reading
#   agroflow/<orgId>/<deviceId>/heartbeat
_TOPIC_READING = re.compile(
    r"^agroflow/(?P<org>[0-9a-fA-F-]+)/(?P<farm>[0-9a-fA-F-]+)/"
    r"(?P<zone>[0-9a-fA-F-]+)/(?P<sensor>[0-9a-fA-F-]+)/reading$"
)
_TOPIC_HEARTBEAT = re.compile(
    r"^agroflow/(?P<org>[0-9a-fA-F-]+)/(?P<device>[0-9a-fA-F-]+)/heartbeat$"
)


def _parse_uuid(s: str) -> uuid.UUID | None:
    try:
        if len(s) == 32:  # sin guiones
            return uuid.UUID(hex=s)
        return uuid.UUID(s)
    except (ValueError, TypeError):
        return None


class TelemetryService:
    """Procesa mensajes MQTT y los persiste."""

    def __init__(
        self,
        repo: TelemetryRepository | None = None,
        alert_engine: AlertEngine | None = None,
    ) -> None:
        self.repo = repo or TelemetryRepository()
        self.alert_engine = alert_engine or get_alert_engine()
        # Cache de ultimas lecturas T+HR por device para derivar VPD.
        # Se mantiene en memoria del proceso; suficiente para ventanas cortas.
        self._th_cache: dict[uuid.UUID, dict[str, tuple[float, datetime]]] = defaultdict(dict)

    # =============================================== handle_reading

    async def handle_reading(
        self,
        db: AsyncSession,
        *,
        topic: str,
        payload_raw: bytes,
    ) -> None:
        """Procesa un mensaje publicado a `.../reading`."""
        m = _TOPIC_READING.match(topic)
        if not m:
            log.debug("topic_unknown", topic=topic)
            return

        sensor_id = _parse_uuid(m.group("sensor"))
        zone_id = _parse_uuid(m.group("zone"))
        org_id_topic = _parse_uuid(m.group("org"))
        if sensor_id is None or zone_id is None or org_id_topic is None:
            log.warning("topic_uuid_invalid", topic=topic)
            return

        try:
            payload = ReadingIn.model_validate_json(payload_raw)
        except ValidationError as exc:
            log.warning("payload_invalid", topic=topic, errors=exc.errors())
            return

        # Resolver sensor en DB (cache podría ir aqui en el futuro)
        resolved = await self.repo.resolve_sensor(db, sensor_id=sensor_id)
        if resolved is None:
            log.warning("unknown_sensor", sensor_id=str(sensor_id), topic=topic)
            mqtt_messages_processed_total.labels(
                topic_kind="reading", outcome="unknown_sensor",
            ).inc()
            return
        sensor, device, _zone, sensor_type_ref = resolved

        # Multi-tenant: el org del topic debe coincidir con el del device
        if device.org_id != org_id_topic:
            log.warning(
                "cross_org_topic_rejected",
                topic=topic,
                expected_org=str(device.org_id),
                got_org=str(org_id_topic),
            )
            return

        quality = payload.q

        # Resolver ts (epoch → datetime UTC). ts=0 → usar received_at + Q.
        if payload.ts == 0:
            ts = datetime.now(UTC)
            quality |= Q_NO_TIME_SYNC
        else:
            ts = datetime.fromtimestamp(payload.ts, tz=UTC)

        # Out-of-range: catalogo sensor_types (FK) + fallback canonico.
        if payload.v is not None:
            v_check = self._check_range(
                sensor_type=sensor.sensor_type,
                value=payload.v,
                type_ref=sensor_type_ref,
            )
            if not v_check:
                quality |= Q_OUT_OF_RANGE
                log.debug(
                    "reading_out_of_range",
                    sensor_id=str(sensor_id),
                    sensor_type=sensor.sensor_type,
                    value=payload.v,
                )

        # Persistir lectura crud
        await self.repo.insert_reading(
            db,
            ts=ts,
            sensor_id=sensor_id,
            zone_id=sensor.zone_id,
            value_num=payload.v,
            value_json=payload.vj,
            quality_flag=quality,
        )
        mqtt_messages_processed_total.labels(
            topic_kind="reading", outcome="ok",
        ).inc()
        telemetry_readings_persisted_total.labels(
            sensor_type=sensor.sensor_type,
        ).inc()

        # Derivacion de VPD on-write
        if payload.v is not None and sensor.sensor_type in ("air_temperature", "humidity"):
            self._th_cache[device.id][sensor.sensor_type] = (payload.v, ts)
            await self._maybe_derive_vpd(db, device_id=device.id, ts=ts)

        # Motor de alertas: solo si la lectura no esta marcada out-of-range
        # ni vino sin tiempo (quality=Q_OK). Y solo con valor numerico.
        if payload.v is not None and (quality & Q_OUT_OF_RANGE) == 0:
            try:
                await self.alert_engine.evaluate_reading(
                    db, sensor=sensor, value=payload.v, ts=ts,
                )
            except Exception as exc:  # noqa: BLE001
                log.exception(
                    "alert_engine_error",
                    sensor_id=str(sensor_id),
                    error=str(exc),
                )

        await db.commit()

        # Realtime: emitir snapshot de lectura (fuera de la transaccion DB)
        try:
            await get_events().reading_created(
                org_id=device.org_id,
                zone_id=sensor.zone_id,
                sensor_id=sensor.id,
                sensor_type=sensor.sensor_type,
                value=payload.v,
                ts_epoch=int(ts.timestamp()),
                quality=quality,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "realtime_reading_emit_failed",
                sensor_id=str(sensor_id),
                error=str(exc),
            )

    # ================================================== handle_heartbeat

    async def handle_heartbeat(
        self,
        db: AsyncSession,
        *,
        topic: str,
        payload_raw: bytes,
    ) -> None:
        m = _TOPIC_HEARTBEAT.match(topic)
        if not m:
            return

        device_id = _parse_uuid(m.group("device"))
        if device_id is None:
            return

        try:
            payload = HeartbeatIn.model_validate_json(payload_raw)
        except ValidationError as exc:
            log.warning("heartbeat_invalid", topic=topic, errors=exc.errors())
            return

        device = await self.repo.get_device_by_id(db, device_id=device_id)
        if device is None:
            log.warning("heartbeat_unknown_device", device_id=str(device_id))
            return

        ts = (
            datetime.fromtimestamp(payload.ts, tz=UTC)
            if payload.ts > 0
            else datetime.now(UTC)
        )
        await self.repo.touch_device_last_seen(db, device_id=device_id, ts=ts)
        await db.commit()
        mqtt_messages_processed_total.labels(
            topic_kind="heartbeat", outcome="ok",
        ).inc()
        log.debug("heartbeat_received", device_id=str(device_id))

    # ================================================== helpers

    # Rangos canonicos de fallback. Solo se usan cuando el sensor no
    # esta linkeado al catalogo `sensor_types` (legacy) o cuando el
    # catalogo no define min/max para ese tipo.
    _CANONICAL_RANGES: dict[str, tuple[float, float]] = {
        "air_temperature": (-40, 85),
        "humidity": (0, 100),
        "pressure": (300, 1100),
        "soil_moisture": (0, 100),
        "soil_temperature": (-10, 60),
        "ph": (0, 14),
        "ec": (0, 20),
        "battery_v": (0, 5),
        "cpu_temp": (-20, 125),
        "cpu_load": (0, 100),
        "rssi": (-150, 0),
        "vpd": (0, 10),
    }

    def _check_range(
        self,
        *,
        sensor_type: str,
        value: float,
        type_ref: SensorType | None = None,
    ) -> bool:
        """Valida value contra el rango plausible del sensor_type.

        Orden de resolucion:
          1. type_ref.min_value/max_value del catalogo sensor_types.
          2. Tabla canonica hardcoded como fallback.
          3. Sin restriccion si el tipo es desconocido.
        """
        if type_ref is not None:
            if type_ref.value_kind != "num":
                return True
            lo = type_ref.min_value
            hi = type_ref.max_value
            if lo is not None and hi is not None:
                return lo <= value <= hi
            if lo is not None:
                return value >= lo
            if hi is not None:
                return value <= hi
            return True
        lo_hi = self._CANONICAL_RANGES.get(sensor_type)
        if lo_hi is None:
            return True
        lo, hi = lo_hi
        return lo <= value <= hi

    async def _maybe_derive_vpd(
        self,
        db: AsyncSession,
        *,
        device_id: uuid.UUID,
        ts: datetime,
    ) -> None:
        """Si tenemos T y HR recientes del mismo device, escribe un VPD."""
        cache = self._th_cache.get(device_id, {})
        t = cache.get("air_temperature")
        h = cache.get("humidity")
        if t is None or h is None:
            return
        # Frescura: ambos timestamps a menos de 10 min entre si.
        if abs((t[1] - h[1]).total_seconds()) > 600:
            return

        vpd = derive_vpd(t[0], h[0])

        # Buscar un sensor `vpd` colgado del device (si no existe, omitir).
        from sqlalchemy import select

        from agroflow.modules.devices.models import Sensor as SensorModel
        stmt = select(SensorModel).where(
            SensorModel.device_id == device_id,
            SensorModel.sensor_type == "vpd",
        )
        vpd_sensor = (await db.execute(stmt)).scalar_one_or_none()
        if vpd_sensor is None:
            return

        await self.repo.insert_reading(
            db,
            ts=ts,
            sensor_id=vpd_sensor.id,
            zone_id=vpd_sensor.zone_id,
            value_num=vpd,
            quality_flag=Q_SYNTHETIC,
        )


__all__ = [
    "Q_NO_TIME_SYNC", "Q_OK", "Q_OUT_OF_RANGE",
    "Q_SCHEMA_VIOLATION", "Q_SPAM", "Q_SYNTHETIC",
    "TelemetryService",
]
