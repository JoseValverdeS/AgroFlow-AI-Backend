"""Pydantic schemas para Device + endpoints de registro."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DeviceKind = Literal["pi", "mcu", "camera", "gateway"]
DeviceRole = Literal[
    "camera", "sensors", "irrigation", "automation", "backup", "multipurpose"
]
DeviceTransport = Literal["wifi", "lora", "ethernet", "ble"]
DeviceStatus = Literal["provisioned", "online", "offline", "disabled"]

# hardware_uid formato hex con `:` cada 2 bytes (MAC EUI-48: 17 chars; serial Pi: hasta ~50)
HardwareUidHex = Annotated[
    str, Field(pattern=r"^[0-9A-Fa-f:]{11,95}$", description="Hex con `:` cada 2 bytes")
]


class _Camel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# --------------------------------------------------------------------- inputs


class DeviceRegisterIn(BaseModel):
    """Cuerpo de POST /v1/devices/register."""

    serial: Annotated[str, Field(min_length=3, max_length=120)]
    hardware_uid_hex: HardwareUidHex
    template_id: uuid.UUID
    name: str | None = Field(default=None, max_length=200)
    firmware: str | None = Field(default=None, max_length=64)
    transport: DeviceTransport | None = None  # si no, hereda del template
    role: DeviceRole | None = None
    zone_id: uuid.UUID | None = None  # si se quiere asignar al alta
    meta: dict[str, Any] = Field(default_factory=dict)


class DevicePatchIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    firmware: str | None = Field(default=None, max_length=64)
    role: DeviceRole | None = None
    status: DeviceStatus | None = None
    meta: dict[str, Any] | None = None


# -------------------------------------------------------------------- outputs


class DeviceOut(_Camel):
    id: uuid.UUID
    org_id: uuid.UUID = Field(serialization_alias="orgId")
    serial: str
    name: str | None = None
    type: DeviceKind
    role: DeviceRole
    transport: DeviceTransport
    firmware: str | None = None
    hardware_uid_hex: str | None = Field(default=None, serialization_alias="hardwareUidHex")
    template_id: uuid.UUID | None = Field(default=None, serialization_alias="templateId")
    mqtt_username: str = Field(serialization_alias="mqttUsername")
    status: DeviceStatus
    last_seen_at: datetime | None = Field(default=None, serialization_alias="lastSeenAt")
    meta_json: dict | None = Field(default=None, serialization_alias="meta")
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class SensorBriefOut(_Camel):
    id: uuid.UUID
    sensor_type: str = Field(serialization_alias="sensorType")
    unit: str
    name: str | None = None


class SensorCreatedOut(_Camel):
    """Respuesta de POST /v1/devices/{id}/sensors.

    Mas rica que `SensorBriefOut` (que usa claim/register): incluye el FK al
    catalogo, device, zona y created_at. Se mantiene aparte para no alterar
    el shape de claim/register. Serializa camelCase como el resto del modulo.
    """

    id: uuid.UUID
    sensor_type: str = Field(serialization_alias="sensorType")
    sensor_type_id: uuid.UUID | None = Field(
        default=None, serialization_alias="sensorTypeId"
    )
    unit: str
    name: str | None = None
    device_id: uuid.UUID = Field(serialization_alias="deviceId")
    zone_id: uuid.UUID | None = Field(default=None, serialization_alias="zoneId")
    created_at: datetime = Field(serialization_alias="createdAt")


class DeviceRegisterOut(_Camel):
    """Respuesta de POST /v1/devices/register.

    `mqtt_password` se devuelve **una sola vez** en claro.
    """

    device: DeviceOut
    sensors: list[SensorBriefOut]
    mqtt_username: str = Field(serialization_alias="mqttUsername")
    mqtt_password: str = Field(serialization_alias="mqttPassword")


class DeviceCredentialsOut(_Camel):
    """Respuesta de POST /v1/devices/{id}/rotate-credentials.

    Mismo formato que credenciales al registrar: mqtt_password en claro
    una sola vez. El backend NO la persiste; el operador debe reflejarla
    en el `passwords` file de Mosquitto.
    """

    device_id: uuid.UUID = Field(serialization_alias="deviceId")
    mqtt_username: str = Field(serialization_alias="mqttUsername")
    mqtt_password: str = Field(serialization_alias="mqttPassword")
    rotated_at: datetime = Field(serialization_alias="rotatedAt")
    # Aviso operativo: hoy el backend NO sincroniza el broker automaticamente.
    note: str = (
        "Guarde esta password de inmediato; no se volvera a mostrar. "
        "La sincronizacion con Mosquitto (passwords file + reload del broker) "
        "queda pendiente como TODO operativo: la nueva credencial no sera "
        "aceptada hasta reflejarla en el broker."
    )


class SensorAddIn(BaseModel):
    """Cuerpo de POST /v1/devices/{id}/sensors.

    Permite agregar un sensor a un device ya registrado cuando el
    blueprint del template no lo incluia.
    """

    sensor_type: Annotated[str, Field(min_length=2, max_length=64)]
    unit: Annotated[str, Field(min_length=1, max_length=32)]
    name: str | None = Field(default=None, max_length=120)
    zone_id: uuid.UUID | None = None
    calibration: dict[str, Any] | None = None
    notes: str | None = None


__all__ = [
    "DeviceCredentialsOut", "DeviceKind", "DeviceOut", "DevicePatchIn",
    "DeviceRegisterIn", "DeviceRegisterOut", "DeviceRole", "DeviceStatus",
    "DeviceTransport", "HardwareUidHex", "SensorAddIn", "SensorBriefOut",
    "SensorCreatedOut",
]
