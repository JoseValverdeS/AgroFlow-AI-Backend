"""Modelos ORM del módulo `devices`.

Tablas:
    - devices   : Pi / MCU / cámara registrados en el sistema.
    - sensors   : sensores físicos asociados a un device, opcionalmente a una zona.
    - actuators : bomba / válvula / luz / etc., con estado actual.

Notas:
    - `mqtt_username` y la password (no almacenada aquí en claro) viven en
      Mosquitto. Aquí sólo guardamos el username para trazar / rotar.
    - `last_seen_at` se actualiza desde el suscriptor MQTT al recibir
      `agroflow/<org>/<device>/heartbeat` (§6.3).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agroflow.core.db import (
    Base,
    TimestampMixin,
    uuid_fk,
    uuid_pk,
)
from agroflow.core.types import ArrayOrJsonText

if TYPE_CHECKING:
    from agroflow.modules.farms.models import Zone
    from agroflow.modules.identity.models import Organization
    # Forward refs (clases definidas mas abajo en este mismo modulo).
    # No se importan, solo se anotan.

DEVICE_TYPES: tuple[str, ...] = ("pi", "mcu", "camera", "gateway")
DEVICE_STATUSES: tuple[str, ...] = ("provisioned", "online", "offline", "disabled")
DEVICE_ROLES: tuple[str, ...] = (
    "camera", "sensors", "irrigation", "automation", "backup", "multipurpose",
)
DEVICE_TRANSPORTS: tuple[str, ...] = ("wifi", "lora", "ethernet", "ble")
ACTUATOR_STATES: tuple[str, ...] = ("on", "off", "unknown", "fault")
SENSOR_VALUE_KINDS: tuple[str, ...] = ("num", "json", "enum")


class Device(Base, TimestampMixin):
    """Una pieza de hardware registrada en una organización."""

    __tablename__ = "devices"

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    serial: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    firmware: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Fase 2 — clasificacion funcional (vs `type` que es hardware-class).
    role: Mapped[str] = mapped_column(
        String(20), nullable=False, default="sensors", server_default="sensors"
    )
    # Medio de transporte del device (wifi | lora | ethernet | ble).
    transport: Mapped[str] = mapped_column(
        String(16), nullable=False, default="wifi", server_default="wifi"
    )
    # Identificador fisico unico del fabricante (MAC ESP32, serial Pi).
    # Nullable hasta backfill historico; al registrar nuevo device es required.
    hardware_uid: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # Metadata libre (lora params, peripherals montados, etc).
    meta_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Plantilla desde la que se registro (NULL si import legacy).
    template_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("device_templates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Username único en Mosquitto (ej: dev_<deviceId>).
    mqtt_username: Mapped[str] = mapped_column(String(120), nullable=False)
    # Hash de la password en formato Mosquitto ($7$iters$salt$hash).
    # Nullable para devices pre-migracion 0010; nuevos siempre lo tienen.
    mqtt_password_hash: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )

    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="provisioned",
        server_default="provisioned",
    )

    organization: Mapped[Organization] = relationship(
        "Organization", back_populates="devices", lazy="raise"
    )
    template: Mapped[DeviceTemplate | None] = relationship(
        "DeviceTemplate", lazy="raise"
    )
    sensors: Mapped[list[Sensor]] = relationship(
        "Sensor",
        back_populates="device",
        cascade="all, delete-orphan",
        lazy="raise",
    )
    actuators: Mapped[list[Actuator]] = relationship(
        "Actuator",
        back_populates="device",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        # UNIQUE por (org_id, serial) — un mismo serial puede repetirse entre orgs.
        UniqueConstraint("org_id", "serial", name="uq_devices_org_id_serial"),
        UniqueConstraint("mqtt_username", name="uq_devices_mqtt_username"),
        UniqueConstraint("hardware_uid", name="uq_devices_hardware_uid"),
        CheckConstraint(
            "type IN ('pi', 'mcu', 'camera', 'gateway')",
            name="type_valid",
        ),
        CheckConstraint(
            "status IN ('provisioned', 'online', 'offline', 'disabled')",
            name="status_valid",
        ),
        CheckConstraint(
            "role IN ('camera','sensors','irrigation','automation','backup','multipurpose')",
            name="role_valid",
        ),
        CheckConstraint(
            "transport IN ('wifi','lora','ethernet','ble')",
            name="transport_valid",
        ),
        Index("ix_devices_org_status", "org_id", "status"),
        Index("ix_devices_org_role", "org_id", "role"),
    )


class Sensor(Base, TimestampMixin):
    """Sensor lógico montado en un device.

    `zone_id` es nullable porque un sensor puede no estar aún asignado a una
    zona (p.ej. recién registrado).
    """

    __tablename__ = "sensors"

    id: Mapped[uuid.UUID] = uuid_pk()
    device_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("devices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    zone_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # `sensor_type` (string) es la columna historica; ahora apunta tambien
    # a `sensor_type_id` (FK al catalogo). Mantener ambos asegura back-compat
    # mientras se backfilea. En API nuevo se prefiere sensor_type_id.
    sensor_type: Mapped[str] = mapped_column(String(64), nullable=False)
    sensor_type_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("sensor_types.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    calibration_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Idempotency-Key (header HTTP) en POST /v1/devices/{id}/sensors — opcional,
    # para deduplicar reintentos. Migracion 0011.
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)

    device: Mapped[Device] = relationship(
        "Device", back_populates="sensors", lazy="raise"
    )
    zone: Mapped[Zone | None] = relationship("Zone", lazy="raise")
    type_ref: Mapped[SensorType | None] = relationship("SensorType", lazy="raise")

    __table_args__ = (
        Index("ix_sensors_device_type", "device_id", "sensor_type"),
        Index("ix_sensors_zone_type", "zone_id", "sensor_type"),
        Index("ix_sensors_idempotency_key", "idempotency_key"),
    )


class Actuator(Base, TimestampMixin):
    """Actuador físico (bomba, válvula, luz)."""

    __tablename__ = "actuators"

    id: Mapped[uuid.UUID] = uuid_pk()
    device_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("devices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    zone_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    actuator_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    channel: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    current_state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="unknown",
        server_default="unknown",
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    device: Mapped[Device] = relationship(
        "Device", back_populates="actuators", lazy="raise"
    )
    zone: Mapped[Zone | None] = relationship("Zone", lazy="raise")

    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "channel",
            name="uq_actuators_device_id_channel",
        ),
        CheckConstraint(
            "current_state IN ('on', 'off', 'unknown', 'fault')",
            name="current_state_valid",
        ),
        Index("ix_actuators_zone_type", "zone_id", "actuator_type"),
    )


# =============================================================================
# Catalogos (Fase 2): plantillas de hardware + tipos de sensor
# =============================================================================


class DeviceTemplate(Base, TimestampMixin):
    """Plantilla de hardware reutilizable.

    org_id NULL  = preset global (sembrado por migracion).
    org_id NOT NULL = template custom de esa organizacion.

    `sensor_blueprint` describe que sensores se crean automaticamente al
    registrar un Device de esta plantilla.
    """

    __tablename__ = "device_templates"

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    vendor: Mapped[str] = mapped_column(String(64), nullable=False)
    model_code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    device_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    hardware_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    peripherals_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    suggested_roles: Mapped[list[str]] = mapped_column(
        ArrayOrJsonText(String(20)),
        nullable=False,
        default=list,
    )
    sensor_blueprint: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    is_preset: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    __table_args__ = (
        UniqueConstraint(
            "vendor", "model_code", "org_id",
            name="uq_device_templates_vendor_model_org",
        ),
        CheckConstraint(
            "device_kind IN ('pi','mcu','camera','gateway')",
            name="device_kind_valid",
        ),
        Index("ix_device_templates_kind", "device_kind"),
    )


class SensorType(Base):
    """Tipo de sensor canonico. Comparte el namespace entre todas las orgs."""

    __tablename__ = "sensor_types"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    value_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    unit_canonical: Mapped[str | None] = mapped_column(String(32), nullable=True)
    unit_aliases: Mapped[list[str]] = mapped_column(
        ArrayOrJsonText(String(32)),
        nullable=False,
        default=list,
    )
    min_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_schema: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "value_kind IN ('num','json','enum')",
            name="value_kind_valid",
        ),
    )
