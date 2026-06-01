"""Construye kwargs comunes para `aiomqtt.Client`.

Centraliza la decision de TLS / auth / keepalive para que subscriber y
publisher tengan exactamente la misma config. Si `MQTT_TLS_ENABLED=true`,
se inyecta un `tls_params` con un SSLContext correctamente armado.

Diseno:
  - Por default uses los certs del SO (`certifi` / ca-certificates).
  - Si `MQTT_TLS_CA_PATH` apunta a un bundle propio, se carga ese.
  - Si `MQTT_TLS_INSECURE=true`, se desactiva la verificacion del cert
    (SOLO para dev — nunca activar en prod, deja el broker abierto a MITM).
"""

from __future__ import annotations

import ssl
from typing import Any

from agroflow.config import settings


def _build_ssl_context() -> ssl.SSLContext:
    """SSLContext para conectar via MQTT-over-TLS."""
    if settings.mqtt_tls_ca_path:
        ctx = ssl.create_default_context(cafile=settings.mqtt_tls_ca_path)
    else:
        ctx = ssl.create_default_context()
    if settings.mqtt_tls_insecure:
        # SOLO desarrollo. En prod jamas activar.
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def build_mqtt_client_kwargs(
    *, identifier_suffix: str = ""
) -> dict[str, Any]:
    """Devuelve los kwargs para instanciar `aiomqtt.Client`.

    `identifier_suffix` ayuda a distinguir conexiones en logs del broker
    (ej. "-sub", "-pub").
    """
    kwargs: dict[str, Any] = {
        "hostname": settings.mqtt_host,
        "port": settings.mqtt_port,
        "username": settings.mqtt_username,
        "password": settings.mqtt_password.get_secret_value(),
        "identifier": settings.mqtt_client_id + identifier_suffix,
        "keepalive": 30,
    }
    if settings.mqtt_tls_enabled:
        # aiomqtt acepta `tls_context` directamente.
        kwargs["tls_context"] = _build_ssl_context()
    return kwargs


__all__ = ["build_mqtt_client_kwargs"]
