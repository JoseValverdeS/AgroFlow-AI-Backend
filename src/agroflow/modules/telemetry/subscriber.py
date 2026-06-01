"""Cliente MQTT que se conecta a Mosquitto y dispatcha mensajes al service.

- Usa aiomqtt (wrap async sobre paho).
- Se suscribe a `agroflow/+/+/+/+/reading` y `agroflow/+/+/heartbeat`.
- Reconnect con backoff exponencial si pierde conexion.
- Cada mensaje se procesa en su propia AsyncSession (commit por mensaje
  para garantizar at-least-once en caso de crash).
- Es una `asyncio.Task` larga; se cancela limpiamente en el shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import aiomqtt

from agroflow.config import settings
from agroflow.core.db import AsyncSessionLocal
from agroflow.core.logging import get_logger
from agroflow.core.metrics import mqtt_subscriber_connected
from agroflow.modules.irrigation.ack_service import CommandAckService
from agroflow.modules.telemetry.mqtt_client import build_mqtt_client_kwargs
from agroflow.modules.telemetry.service import TelemetryService

log = get_logger(__name__)


TOPIC_READING = "agroflow/+/+/+/+/reading"
TOPIC_STATE = "agroflow/+/+/+/+/state"
TOPIC_HEARTBEAT = "agroflow/+/+/heartbeat"


class MQTTSubscriber:
    """Lifecycle: start() -> .run() (asyncio.Task) -> stop()."""

    def __init__(
        self,
        service: TelemetryService | None = None,
        ack_service: CommandAckService | None = None,
    ) -> None:
        self.service = service or TelemetryService()
        self.ack_service = ack_service or CommandAckService()
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._run(), name="mqtt-subscriber")
        log.info("mqtt_subscriber_started")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stopping.set()
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
        log.info("mqtt_subscriber_stopped")

    # ---------------------------- internals

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                await self._run_once()
                backoff = 1.0  # reset si la conexion duro
            except asyncio.CancelledError:
                raise
            except aiomqtt.MqttError as exc:
                log.warning(
                    "mqtt_connection_lost",
                    error=str(exc),
                    retry_in_s=backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:  # noqa: BLE001
                log.exception("mqtt_unexpected_error", error=str(exc))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    async def _run_once(self) -> None:
        """Una iteracion: conectar, suscribir, leer hasta que falle."""
        client = aiomqtt.Client(
            **build_mqtt_client_kwargs(identifier_suffix="-sub"),
        )
        async with client:
            mqtt_subscriber_connected.set(1)
            log.info(
                "mqtt_connected",
                host=settings.mqtt_host,
                port=settings.mqtt_port,
            )
            await client.subscribe(TOPIC_READING, qos=0)
            await client.subscribe(TOPIC_STATE, qos=1)
            await client.subscribe(TOPIC_HEARTBEAT, qos=0)
            log.info(
                "mqtt_subscribed",
                topics=[TOPIC_READING, TOPIC_STATE, TOPIC_HEARTBEAT],
            )

            try:
                async for message in client.messages:
                    if self._stopping.is_set():
                        break
                    await self._dispatch(message)
            finally:
                mqtt_subscriber_connected.set(0)

    async def _dispatch(self, message: Any) -> None:
        """Resuelve topic → handler. Cada mensaje en su propia session."""
        topic = str(message.topic)
        payload = message.payload if isinstance(message.payload, bytes) else bytes(message.payload)

        try:
            async with AsyncSessionLocal() as session:
                if topic.endswith("/reading"):
                    await self.service.handle_reading(
                        session, topic=topic, payload_raw=payload
                    )
                elif topic.endswith("/state"):
                    await self.ack_service.handle_state(
                        session, topic=topic, payload_raw=payload
                    )
                elif topic.endswith("/heartbeat"):
                    await self.service.handle_heartbeat(
                        session, topic=topic, payload_raw=payload
                    )
                else:
                    log.debug("topic_unhandled", topic=topic)
        except Exception as exc:  # noqa: BLE001
            log.exception("dispatch_error", topic=topic, error=str(exc))


# Singleton accessor (el lifespan lo arranca / detiene)
_subscriber: MQTTSubscriber | None = None


def get_subscriber() -> MQTTSubscriber:
    global _subscriber
    if _subscriber is None:
        _subscriber = MQTTSubscriber()
    return _subscriber


__all__ = ["MQTTSubscriber", "get_subscriber"]
