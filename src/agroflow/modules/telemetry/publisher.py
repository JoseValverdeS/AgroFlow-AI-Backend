"""Cliente MQTT dedicado a publicar mensajes desde el backend.

Tener un publisher independiente del subscriber permite:
- publicar sin esperar a que el subscriber procese cola entrante,
- aislar fallos de conexion (un crash del subscriber no impide commands),
- testear unitariamente con un stub.

Singleton accesible via `get_publisher()`. El lifespan lo arranca/detiene.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

import aiomqtt

from agroflow.core.logging import get_logger
from agroflow.core.metrics import mqtt_publisher_connected
from agroflow.modules.telemetry.mqtt_client import build_mqtt_client_kwargs

log = get_logger(__name__)


class MQTTPublisher:
    """Cliente MQTT solo-publish con auto-reconnect."""

    def __init__(self) -> None:
        self._client: aiomqtt.Client | None = None
        self._lock = asyncio.Lock()
        self._stopping = asyncio.Event()
        self._connect_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._connect_task is not None:
            return
        self._stopping.clear()
        self._connect_task = asyncio.create_task(
            self._maintain_connection(), name="mqtt-publisher"
        )
        log.info("mqtt_publisher_started")

    async def stop(self) -> None:
        if self._connect_task is None:
            return
        self._stopping.set()
        self._connect_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._connect_task
        self._connect_task = None
        self._client = None
        log.info("mqtt_publisher_stopped")

    async def publish(
        self,
        topic: str,
        payload: dict[str, Any] | bytes | str,
        *,
        qos: int = 1,
        retain: bool = False,
    ) -> bool:
        """Publica al broker. Devuelve True si pudo, False si no hay conexion.

        NUNCA bloquea esperando reconnect: si el cliente no esta listo,
        loguea y devuelve False. La capa que llama decide si reintentar.
        """
        if self._client is None:
            log.warning("mqtt_publish_no_client", topic=topic)
            return False

        if isinstance(payload, dict):
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        elif isinstance(payload, str):
            body = payload.encode("utf-8")
        else:
            body = payload

        try:
            await self._client.publish(topic, payload=body, qos=qos, retain=retain)
            return True
        except aiomqtt.MqttError as exc:
            log.warning("mqtt_publish_failed", topic=topic, error=str(exc))
            return False

    # ----------------------------- internals

    async def _maintain_connection(self) -> None:
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                async with aiomqtt.Client(
                    **build_mqtt_client_kwargs(identifier_suffix="-pub"),
                ) as client:
                    async with self._lock:
                        self._client = client
                    mqtt_publisher_connected.set(1)
                    log.info("mqtt_publisher_connected")
                    backoff = 1.0
                    # Mantener viva la conexion hasta stop o error
                    while not self._stopping.is_set():
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                async with self._lock:
                    self._client = None
                mqtt_publisher_connected.set(0)
                raise
            except aiomqtt.MqttError as exc:
                async with self._lock:
                    self._client = None
                mqtt_publisher_connected.set(0)
                log.warning(
                    "mqtt_publisher_disconnected",
                    error=str(exc),
                    retry_in_s=backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:  # noqa: BLE001
                async with self._lock:
                    self._client = None
                mqtt_publisher_connected.set(0)
                log.exception("mqtt_publisher_unexpected", error=str(exc))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)


_publisher: MQTTPublisher | None = None


def get_publisher() -> MQTTPublisher:
    global _publisher
    if _publisher is None:
        _publisher = MQTTPublisher()
    return _publisher


__all__ = ["MQTTPublisher", "get_publisher"]
