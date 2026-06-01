"""catalogs (device_templates + sensor_types) with seeds

Crea las dos tablas canonicas de catalogo:

- device_templates : plantillas de hardware reutilizables. org_id NULL
  = preset global (read-only). org_id NOT NULL = template custom de
  esa org.
- sensor_types     : taxonomia cerrada de tipos de sensor con unidad
  canonica, rangos plausibles y JSON Schema opcional.

Tambien anade `sensors.sensor_type_id` (FK nullable hacia sensor_types,
para no romper datos existentes) y FK de `devices.template_id` ahora
que device_templates existe.

Seeds:
- 8 device_templates preset (XIAO + BME280, Pi 5, Pi AI Camera, gateway, ...)
- 20 sensor_types canonicos (alineados con frontend SensorMetric +
  pressure + system metrics + vision_event + lora_link).

Revision ID: 0003_catalogs
Revises: 0002_devices_extension
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_catalogs"
down_revision: str | None = "0002_devices_extension"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.text:
    return sa.text("NOW()")


def _uuid_v7_text() -> str:
    """Genera un UUID v4 como string para seeds.

    Idealmente seria v7 (como produccion), pero para seeds estables nos
    sirve v4. Lo que importa es que sean unicos y conocidos.
    """
    return str(uuid.uuid4())


def upgrade() -> None:
    # ===================================================================
    # 1) device_templates
    # ===================================================================
    op.create_table(
        "device_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("vendor", sa.String(length=64), nullable=False),
        sa.Column("model_code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("device_kind", sa.String(length=16), nullable=False),
        sa.Column("hardware_json", postgresql.JSONB, nullable=False),
        sa.Column("peripherals_json", postgresql.JSONB, nullable=False),
        sa.Column(
            "suggested_roles",
            postgresql.ARRAY(sa.String(length=20)),
            nullable=False,
            server_default=sa.text("'{}'::varchar[]"),
        ),
        sa.Column("sensor_blueprint", postgresql.JSONB, nullable=True),
        sa.Column("is_preset", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"],
            name="fk_device_templates_org_id_organizations",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "device_kind IN ('pi','mcu','camera','gateway')",
            name="ck_device_templates_device_kind_valid",
        ),
        sa.UniqueConstraint(
            "vendor", "model_code", "org_id",
            name="uq_device_templates_vendor_model_org",
        ),
    )
    op.create_index("ix_device_templates_org_id", "device_templates", ["org_id"])
    op.create_index("ix_device_templates_kind", "device_templates", ["device_kind"])

    # FK pendiente desde la migracion 0002
    op.create_foreign_key(
        "fk_devices_template_id_device_templates",
        "devices", "device_templates",
        ["template_id"], ["id"],
        ondelete="SET NULL",
    )

    # ===================================================================
    # 2) sensor_types
    # ===================================================================
    op.create_table(
        "sensor_types",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("value_kind", sa.String(length=16), nullable=False),
        sa.Column("unit_canonical", sa.String(length=32), nullable=True),
        sa.Column(
            "unit_aliases",
            postgresql.ARRAY(sa.String(length=32)),
            nullable=False,
            server_default=sa.text("'{}'::varchar[]"),
        ),
        sa.Column("min_value", sa.Float(), nullable=True),
        sa.Column("max_value", sa.Float(), nullable=True),
        sa.Column("value_schema", postgresql.JSONB, nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.UniqueConstraint("code", name="uq_sensor_types_code"),
        sa.CheckConstraint(
            "value_kind IN ('num','json','enum')",
            name="ck_sensor_types_value_kind_valid",
        ),
    )

    # ===================================================================
    # 3) sensors.sensor_type_id (nullable hasta backfill)
    # ===================================================================
    op.add_column(
        "sensors",
        sa.Column("sensor_type_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_sensors_sensor_type_id_sensor_types",
        "sensors", "sensor_types",
        ["sensor_type_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_sensors_sensor_type_id", "sensors", ["sensor_type_id"])

    # ===================================================================
    # 4) SEEDS — sensor_types
    # ===================================================================
    sensor_types_seed = [
        # (code, display_name, category, value_kind, unit, min, max)
        ("soil_moisture",    "Humedad de suelo",      "soil",          "num",  "%",       0,    100),
        ("soil_temperature", "Temperatura de suelo",  "soil",          "num",  "C",     -10,     60),
        ("air_temperature",  "Temperatura ambiente",  "environmental", "num",  "C",     -40,     85),
        ("humidity",         "Humedad relativa aire", "environmental", "num",  "%RH",     0,    100),
        ("pressure",         "Presion barometrica",   "environmental", "num",  "hPa",   300,   1100),
        ("ph",               "pH",                    "soil",          "num",  "pH",      0,     14),
        ("ec",               "Conductividad",         "soil",          "num",  "mS/cm",   0,     20),
        ("light_intensity",  "Iluminancia",           "environmental", "num",  "lux",     0, 200000),
        ("vpd",              "Vapor Pressure Deficit","environmental", "num",  "kPa",     0,     10),
        ("rainfall_24h",     "Lluvia 24h",            "environmental", "num",  "mm",      0,    500),
        ("wind_speed",       "Velocidad viento",      "environmental", "num",  "m/s",     0,     80),
        ("gdd_accumulated",  "GDD acumulado",         "derived",       "num",  "C-day",   0,  10000),
        ("vision_event",     "Evento de vision",      "vision",        "json", "event",None,   None),
        ("lora_link",        "LoRa link stats",       "radio",         "json", "link", None,   None),
        ("cpu_temp",         "Temperatura CPU",       "system",        "num",  "C",     -20,    125),
        ("cpu_load",         "Carga CPU",             "system",        "num",  "%",       0,    100),
        ("mem_free",         "Memoria libre",         "system",        "num",  "MiB",     0,  65536),
        ("disk_free",        "Disco libre",           "system",        "num",  "MiB",     0, 16777216),
        ("battery_v",        "Voltaje bateria",       "system",        "num",  "V",       0,      5),
        ("rssi",             "RSSI radio",            "radio",         "num",  "dBm",  -150,      0),
    ]

    sensor_types_table = sa.table(
        "sensor_types",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("display_name", sa.String),
        sa.column("category", sa.String),
        sa.column("value_kind", sa.String),
        sa.column("unit_canonical", sa.String),
        sa.column("min_value", sa.Float),
        sa.column("max_value", sa.Float),
    )

    op.bulk_insert(
        sensor_types_table,
        [
            {
                "id": _uuid_v7_text(),
                "code": code,
                "display_name": name,
                "category": cat,
                "value_kind": vk,
                "unit_canonical": unit,
                "min_value": mn,
                "max_value": mx,
            }
            for (code, name, cat, vk, unit, mn, mx) in sensor_types_seed
        ],
    )

    # ===================================================================
    # 5) SEEDS — device_templates (presets globales)
    # ===================================================================
    # Bluprint que se usa para auto-crear sensores al registrar un device:
    bme280_blueprint = {
        "default_sensors": [
            {"sensor_type": "air_temperature", "unit": "C",   "name": "BME280 T"},
            {"sensor_type": "humidity",        "unit": "%RH", "name": "BME280 HR"},
            {"sensor_type": "pressure",        "unit": "hPa", "name": "BME280 P"},
            {"sensor_type": "battery_v",       "unit": "V",   "name": "LiPo"},
        ]
    }
    pi_system_blueprint = {
        "default_sensors": [
            {"sensor_type": "cpu_temp",  "unit": "C",   "name": "Pi CPU T"},
            {"sensor_type": "cpu_load",  "unit": "%",   "name": "Pi CPU load"},
            {"sensor_type": "mem_free",  "unit": "MiB", "name": "Pi mem free"},
            {"sensor_type": "disk_free", "unit": "MiB", "name": "Pi disk free"},
        ]
    }
    ai_camera_blueprint = {
        "default_sensors": [
            {"sensor_type": "vision_event", "unit": "event", "name": "AI Camera detections"},
        ]
    }

    templates_seed = [
        {
            "vendor": "Seeed", "model_code": "xiao-esp32c3-bme280",
            "display_name": "XIAO ESP32-C3 + BME280 (Wi-Fi)",
            "device_kind": "mcu",
            "hardware": {"boardModel": "XIAO ESP32-C3", "connectivity": ["wifi", "ble"], "powerSource": "battery_lipo"},
            "peripherals": {"sensors": [{"metric": "air_temperature", "count": 1}, {"metric": "humidity", "count": 1}, {"metric": "pressure", "count": 1}], "actuators": [], "cameras": []},
            "roles": ["sensors"],
            "blueprint": bme280_blueprint,
        },
        {
            "vendor": "Seeed", "model_code": "xiao-esp32c3-lora-bme280",
            "display_name": "XIAO ESP32-C3 + BME280 + DX-LR02 (LoRa)",
            "device_kind": "mcu",
            "hardware": {"boardModel": "XIAO ESP32-C3", "connectivity": ["lora"], "powerSource": "battery_lipo"},
            "peripherals": {"sensors": [{"metric": "air_temperature", "count": 1}, {"metric": "humidity", "count": 1}, {"metric": "pressure", "count": 1}], "actuators": [], "cameras": []},
            "roles": ["sensors"],
            "blueprint": bme280_blueprint,
        },
        {
            "vendor": "Seeed", "model_code": "xiao-esp32c3-relay",
            "display_name": "XIAO ESP32-C3 + Relay (Wi-Fi)",
            "device_kind": "mcu",
            "hardware": {"boardModel": "XIAO ESP32-C3", "connectivity": ["wifi"], "powerSource": "mains"},
            "peripherals": {"sensors": [], "actuators": [{"kind": "relay", "count": 1}], "cameras": []},
            "roles": ["irrigation", "automation"],
            "blueprint": {"default_sensors": []},
        },
        {
            "vendor": "Raspberry Pi", "model_code": "pi5-4gb",
            "display_name": "Raspberry Pi 5 (4GB)",
            "device_kind": "pi",
            "hardware": {"boardModel": "RPi 5 4GB", "connectivity": ["ethernet", "wifi"], "powerSource": "mains"},
            "peripherals": {"sensors": [], "actuators": [], "cameras": []},
            "roles": ["multipurpose", "sensors"],
            "blueprint": pi_system_blueprint,
        },
        {
            "vendor": "Raspberry Pi", "model_code": "pi5-8gb",
            "display_name": "Raspberry Pi 5 (8GB)",
            "device_kind": "pi",
            "hardware": {"boardModel": "RPi 5 8GB", "connectivity": ["ethernet", "wifi"], "powerSource": "mains"},
            "peripherals": {"sensors": [], "actuators": [], "cameras": []},
            "roles": ["multipurpose"],
            "blueprint": pi_system_blueprint,
        },
        {
            "vendor": "Raspberry Pi", "model_code": "pi5-gateway-lora",
            "display_name": "Raspberry Pi 5 Gateway + DX-LR02",
            "device_kind": "gateway",
            "hardware": {"boardModel": "RPi 5 4GB", "connectivity": ["ethernet", "wifi", "lora"], "powerSource": "mains"},
            "peripherals": {"sensors": [], "actuators": [], "cameras": []},
            "roles": ["backup", "multipurpose"],
            "blueprint": pi_system_blueprint,
        },
        {
            "vendor": "Raspberry Pi", "model_code": "pi5-ai-camera",
            "display_name": "Raspberry Pi 5 + AI Camera",
            "device_kind": "pi",
            "hardware": {"boardModel": "RPi 5 4GB", "connectivity": ["ethernet", "wifi"], "powerSource": "mains"},
            "peripherals": {"sensors": [], "actuators": [], "cameras": [{"model": "IMX500", "count": 1, "aiOnDevice": True}]},
            "roles": ["camera"],
            "blueprint": ai_camera_blueprint,
        },
        {
            "vendor": "Raspberry Pi", "model_code": "pi-ai-cam-imx500",
            "display_name": "Raspberry Pi AI Camera (IMX500) standalone",
            "device_kind": "camera",
            "hardware": {"boardModel": "IMX500 + RP2040", "connectivity": ["mipi-csi"], "powerSource": "host"},
            "peripherals": {"sensors": [], "actuators": [], "cameras": [{"model": "IMX500", "count": 1, "aiOnDevice": True}]},
            "roles": ["camera"],
            "blueprint": ai_camera_blueprint,
        },
    ]

    templates_table = sa.table(
        "device_templates",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("org_id", postgresql.UUID(as_uuid=True)),
        sa.column("vendor", sa.String),
        sa.column("model_code", sa.String),
        sa.column("display_name", sa.String),
        sa.column("device_kind", sa.String),
        sa.column("hardware_json", postgresql.JSONB),
        sa.column("peripherals_json", postgresql.JSONB),
        sa.column("suggested_roles", postgresql.ARRAY(sa.String)),
        sa.column("sensor_blueprint", postgresql.JSONB),
        sa.column("is_preset", sa.Boolean),
    )

    op.bulk_insert(
        templates_table,
        [
            {
                "id": _uuid_v7_text(),
                "org_id": None,  # preset global
                "vendor": t["vendor"],
                "model_code": t["model_code"],
                "display_name": t["display_name"],
                "device_kind": t["device_kind"],
                "hardware_json": t["hardware"],
                "peripherals_json": t["peripherals"],
                "suggested_roles": t["roles"],
                "sensor_blueprint": t["blueprint"],
                "is_preset": True,
            }
            for t in templates_seed
        ],
    )


def downgrade() -> None:
    op.drop_index("ix_sensors_sensor_type_id", table_name="sensors")
    op.drop_constraint("fk_sensors_sensor_type_id_sensor_types", "sensors", type_="foreignkey")
    op.drop_column("sensors", "sensor_type_id")

    op.drop_table("sensor_types")

    op.drop_constraint("fk_devices_template_id_device_templates", "devices", type_="foreignkey")
    op.drop_index("ix_device_templates_kind", table_name="device_templates")
    op.drop_index("ix_device_templates_org_id", table_name="device_templates")
    op.drop_table("device_templates")
