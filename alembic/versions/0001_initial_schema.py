"""initial schema

Crea TODO el esquema base de AgroFlow AI:
    - Extensión TimescaleDB.
    - Tablas del modelo de datos (§7.1 del blueprint).
    - Hypertable `telemetry_readings` (§7.2).
    - Políticas de compresión y retención.
    - Continuous aggregate `telemetry_readings_1m` con su refresh policy.

Esta migración está escrita a mano (no autogenerate) para controlar el orden
de creación y los comandos específicos de TimescaleDB.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-05-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# Settings: usado para parametrizar políticas Timescale desde .env
from agroflow.config import settings

# ---------------------------------------------------------------------------
# Identidad de la revisión
# ---------------------------------------------------------------------------
revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# ---------------------------------------------------------------------------
# Helpers locales
# ---------------------------------------------------------------------------
def _now_default() -> sa.text:
    """Default `NOW()` server-side para columnas timestamptz."""
    return sa.text("NOW()")


def _uuid_col(*, primary_key: bool = False, nullable: bool = False) -> sa.Column:
    """Columna UUID estándar (sin default server-side; el default lo pone Python)."""
    return sa.Column(
        "id" if primary_key else "uuid_col",
        postgresql.UUID(as_uuid=True),
        primary_key=primary_key,
        nullable=nullable,
    )


# ===========================================================================
# UPGRADE
# ===========================================================================
def upgrade() -> None:
    # -----------------------------------------------------------------------
    # 0) Extensiones Postgres / TimescaleDB
    # -----------------------------------------------------------------------
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")

    # -----------------------------------------------------------------------
    # 1) organizations
    # -----------------------------------------------------------------------
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default="UTC",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("name", name="uq_organizations_name"),
    )
    op.create_index(
        "ix_organizations_deleted_at",
        "organizations",
        ["deleted_at"],
    )

    # -----------------------------------------------------------------------
    # 2) users
    # -----------------------------------------------------------------------
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False, server_default="viewer"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"],
            name="fk_users_org_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("org_id", "email", name="uq_users_org_id_email"),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'agronomist', 'operator', 'viewer')",
            name="ck_users_role_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'invited', 'suspended', 'disabled')",
            name="ck_users_status_valid",
        ),
    )
    op.create_index("ix_users_org_id", "users", ["org_id"])
    op.create_index("ix_users_email_lower", "users", ["email"])

    # -----------------------------------------------------------------------
    # 3) sessions
    # -----------------------------------------------------------------------
    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=255), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("ip", postgresql.INET, nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name="fk_sessions_user_id_users",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])
    op.create_index("ix_sessions_user_expires", "sessions", ["user_id", "expires_at"])

    # -----------------------------------------------------------------------
    # 4) farms
    # -----------------------------------------------------------------------
    op.create_table(
        "farms",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("location_lat", sa.Float(), nullable=True),
        sa.Column("location_lon", sa.Float(), nullable=True),
        sa.Column("area_m2", sa.Float(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"],
            name="fk_farms_org_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("area_m2 IS NULL OR area_m2 >= 0", name="ck_farms_area_m2_nonneg"),
        sa.CheckConstraint(
            "location_lat IS NULL OR (location_lat BETWEEN -90 AND 90)",
            name="ck_farms_lat_range",
        ),
        sa.CheckConstraint(
            "location_lon IS NULL OR (location_lon BETWEEN -180 AND 180)",
            name="ck_farms_lon_range",
        ),
    )
    op.create_index("ix_farms_org_id", "farms", ["org_id"])
    op.create_index("ix_farms_deleted_at", "farms", ["deleted_at"])
    op.create_index("ix_farms_org_name", "farms", ["org_id", "name"])

    # -----------------------------------------------------------------------
    # 5) zones
    # -----------------------------------------------------------------------
    op.create_table(
        "zones",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("farm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("crop_type", sa.String(length=120), nullable=True),
        sa.Column("area_m2", sa.Float(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farms.id"],
            name="fk_zones_farm_id_farms",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("area_m2 IS NULL OR area_m2 >= 0", name="ck_zones_area_m2_nonneg"),
    )
    op.create_index("ix_zones_farm_id", "zones", ["farm_id"])
    op.create_index("ix_zones_deleted_at", "zones", ["deleted_at"])
    op.create_index("ix_zones_farm_name", "zones", ["farm_id", "name"])

    # -----------------------------------------------------------------------
    # 6) devices
    # -----------------------------------------------------------------------
    op.create_table(
        "devices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("serial", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("firmware", sa.String(length=64), nullable=True),
        sa.Column("mqtt_username", sa.String(length=120), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="provisioned"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"],
            name="fk_devices_org_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("serial", name="uq_devices_serial"),
        sa.UniqueConstraint("mqtt_username", name="uq_devices_mqtt_username"),
        sa.CheckConstraint(
            "type IN ('pi', 'mcu', 'camera', 'gateway')",
            name="ck_devices_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('provisioned', 'online', 'offline', 'disabled')",
            name="ck_devices_status_valid",
        ),
    )
    op.create_index("ix_devices_org_id", "devices", ["org_id"])
    op.create_index("ix_devices_org_status", "devices", ["org_id", "status"])

    # -----------------------------------------------------------------------
    # 7) sensors
    # -----------------------------------------------------------------------
    op.create_table(
        "sensors",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sensor_type", sa.String(length=64), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("calibration_json", postgresql.JSONB, nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"],
            name="fk_sensors_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_sensors_zone_id_zones",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_sensors_device_id", "sensors", ["device_id"])
    op.create_index("ix_sensors_zone_id", "sensors", ["zone_id"])
    op.create_index("ix_sensors_device_type", "sensors", ["device_id", "sensor_type"])
    op.create_index("ix_sensors_zone_type", "sensors", ["zone_id", "sensor_type"])

    # -----------------------------------------------------------------------
    # 8) actuators
    # -----------------------------------------------------------------------
    op.create_table(
        "actuators",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actuator_type", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("channel", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_state", sa.String(length=16), nullable=False, server_default="unknown"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"],
            name="fk_actuators_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_actuators_zone_id_zones",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("device_id", "channel", name="uq_actuators_device_id_channel"),
        sa.CheckConstraint(
            "current_state IN ('on', 'off', 'unknown', 'fault')",
            name="ck_actuators_current_state_valid",
        ),
    )
    op.create_index("ix_actuators_device_id", "actuators", ["device_id"])
    op.create_index("ix_actuators_zone_id", "actuators", ["zone_id"])
    op.create_index("ix_actuators_zone_type", "actuators", ["zone_id", "actuator_type"])

    # -----------------------------------------------------------------------
    # 9) commands  (creada antes que rule_executions porque RuleExecution la
    #    referencia)
    # -----------------------------------------------------------------------
    op.create_table(
        "commands",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actuator_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("payload_json", postgresql.JSONB, nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ack_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_commands_zone_id_zones",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actuator_id"], ["actuators.id"],
            name="fk_commands_actuator_id_actuators",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"],
            name="fk_commands_actor_user_id_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'rule', 'edge')",
            name="ck_commands_source_valid",
        ),
        sa.CheckConstraint(
            "action IN ('on', 'off', 'pulse')",
            name="ck_commands_action_valid",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'dispatched', 'ack', 'failed', 'expired')",
            name="ck_commands_status_valid",
        ),
        sa.CheckConstraint(
            "duration_s IS NULL OR (duration_s >= 1 AND duration_s <= 3600)",
            name="ck_commands_duration_range",
        ),
    )
    op.create_index("ix_commands_zone_id", "commands", ["zone_id"])
    op.create_index("ix_commands_actuator_id", "commands", ["actuator_id"])
    op.create_index("ix_commands_zone_requested", "commands", ["zone_id", "requested_at"])
    op.create_index("ix_commands_status", "commands", ["status"])

    # -----------------------------------------------------------------------
    # 10) rules
    # -----------------------------------------------------------------------
    op.create_table(
        "rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("spec_json", postgresql.JSONB, nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_rules_zone_id_zones",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "kind IN ('irrigation', 'alert')",
            name="ck_rules_kind_valid",
        ),
    )
    op.create_index("ix_rules_zone_id", "rules", ["zone_id"])
    op.create_index("ix_rules_deleted_at", "rules", ["deleted_at"])
    op.create_index("ix_rules_zone_enabled_kind", "rules", ["zone_id", "enabled", "kind"])

    # -----------------------------------------------------------------------
    # 11) rule_executions
    # -----------------------------------------------------------------------
    op.create_table(
        "rule_executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("payload_json", postgresql.JSONB, nullable=True),
        sa.Column("command_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["rules.id"],
            name="fk_rule_executions_rule_id_rules",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["command_id"], ["commands.id"],
            name="fk_rule_executions_command_id_commands",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "result IN ('triggered', 'skipped', 'error')",
            name="ck_rule_executions_result_valid",
        ),
    )
    op.create_index("ix_rule_executions_rule_id", "rule_executions", ["rule_id"])
    op.create_index(
        "ix_rule_executions_rule_started",
        "rule_executions",
        ["rule_id", "started_at"],
    )

    # -----------------------------------------------------------------------
    # 12) alerts
    # -----------------------------------------------------------------------
    op.create_table(
        "alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("payload_json", postgresql.JSONB, nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("ack_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ack_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_alerts_zone_id_zones",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["rules.id"],
            name="fk_alerts_rule_id_rules",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ack_by"], ["users.id"],
            name="fk_alerts_ack_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by"], ["users.id"],
            name="fk_alerts_resolved_by_users",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "severity IN ('low', 'med', 'high', 'critical')",
            name="ck_alerts_severity_valid",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'acked', 'resolved')",
            name="ck_alerts_status_valid",
        ),
        sa.CheckConstraint(
            "(status <> 'resolved') OR (resolved_at IS NOT NULL)",
            name="ck_alerts_resolved_requires_ts",
        ),
        sa.CheckConstraint(
            "(status <> 'acked') OR (ack_at IS NOT NULL)",
            name="ck_alerts_acked_requires_ts",
        ),
    )
    op.create_index("ix_alerts_zone_id", "alerts", ["zone_id"])
    op.create_index("ix_alerts_zone_created", "alerts", ["zone_id", "created_at"])
    op.create_index("ix_alerts_status_severity", "alerts", ["status", "severity"])

    # -----------------------------------------------------------------------
    # 13) media_assets (v1)
    # -----------------------------------------------------------------------
    op.create_table(
        "media_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("camera_device_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.ForeignKeyConstraint(
            ["camera_device_id"], ["devices.id"],
            name="fk_media_assets_camera_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_media_assets_zone_id_zones",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "kind IN ('video', 'image', 'snapshot', 'stream')",
            name="ck_media_assets_kind_valid",
        ),
        sa.CheckConstraint(
            "duration_s IS NULL OR duration_s >= 0",
            name="ck_media_assets_duration_nonneg",
        ),
    )
    op.create_index("ix_media_assets_camera_device_id", "media_assets", ["camera_device_id"])
    op.create_index(
        "ix_media_assets_camera_started",
        "media_assets",
        ["camera_device_id", "started_at"],
    )

    # -----------------------------------------------------------------------
    # 14) audit_log
    # -----------------------------------------------------------------------
    op.create_table(
        "audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity", sa.String(length=64), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("payload_json", postgresql.JSONB, nullable=True),
        sa.Column("ip", postgresql.INET, nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"],
            name="fk_audit_log_org_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "actor_type IN ('user', 'device', 'system')",
            name="ck_audit_log_actor_type_valid",
        ),
    )
    op.create_index("ix_audit_log_org_id", "audit_log", ["org_id"])
    op.create_index("ix_audit_log_ts", "audit_log", ["ts"])
    op.create_index("ix_audit_log_org_ts", "audit_log", ["org_id", "ts"])
    op.create_index("ix_audit_log_entity", "audit_log", ["entity", "entity_id"])
    op.create_index("ix_audit_log_actor", "audit_log", ["actor_type", "actor_id"])

    # -----------------------------------------------------------------------
    # 15) telemetry_readings  (la futura hypertable)
    # -----------------------------------------------------------------------
    op.create_table(
        "telemetry_readings",
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sensor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("value_num", sa.Float(), nullable=True),
        sa.Column("value_json", postgresql.JSONB, nullable=True),
        sa.Column("quality_flag", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.PrimaryKeyConstraint("ts", "sensor_id", name="pk_telemetry_readings"),
        sa.ForeignKeyConstraint(
            ["sensor_id"], ["sensors.id"],
            name="fk_telemetry_readings_sensor_id_sensors",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"], ["zones.id"],
            name="fk_telemetry_readings_zone_id_zones",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "value_num IS NOT NULL OR value_json IS NOT NULL",
            name="ck_telemetry_readings_value_present",
        ),
        sa.CheckConstraint(
            "quality_flag >= 0",
            name="ck_telemetry_readings_quality_flag_nonneg",
        ),
    )
    op.create_index(
        "ix_telemetry_readings_zone_ts",
        "telemetry_readings",
        ["zone_id", sa.text("ts DESC")],
    )
    op.create_index(
        "ix_telemetry_readings_sensor_ts",
        "telemetry_readings",
        ["sensor_id", sa.text("ts DESC")],
    )

    # -----------------------------------------------------------------------
    # 16) Promover a hypertable
    # -----------------------------------------------------------------------
    chunk_interval = settings.tsdb_chunk_interval  # ej. "1 day"
    op.execute(
        f"""
        SELECT create_hypertable(
            'telemetry_readings',
            'ts',
            chunk_time_interval => INTERVAL '{chunk_interval}',
            if_not_exists => TRUE,
            migrate_data => TRUE
        );
        """
    )

    # -----------------------------------------------------------------------
    # 17) Política de compresión
    # -----------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE telemetry_readings SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'sensor_id, zone_id',
            timescaledb.compress_orderby = 'ts DESC'
        );
        """
    )
    op.execute(
        f"""
        SELECT add_compression_policy(
            'telemetry_readings',
            INTERVAL '{settings.tsdb_compression_after_days} days',
            if_not_exists => TRUE
        );
        """
    )

    # -----------------------------------------------------------------------
    # 18) Política de retención
    # -----------------------------------------------------------------------
    op.execute(
        f"""
        SELECT add_retention_policy(
            'telemetry_readings',
            INTERVAL '{settings.tsdb_retention_days} days',
            if_not_exists => TRUE
        );
        """
    )

    # -----------------------------------------------------------------------
    # 19) Continuous aggregate por minuto
    # -----------------------------------------------------------------------
    op.execute(
        """
        CREATE MATERIALIZED VIEW IF NOT EXISTS telemetry_readings_1m
        WITH (timescaledb.continuous) AS
        SELECT
            sensor_id,
            zone_id,
            time_bucket('1 minute', ts) AS bucket,
            avg(value_num) AS avg_value,
            min(value_num) AS min_value,
            max(value_num) AS max_value,
            count(*)       AS n
        FROM telemetry_readings
        WHERE value_num IS NOT NULL
        GROUP BY sensor_id, zone_id, bucket
        WITH NO DATA;
        """
    )
    op.execute(
        """
        SELECT add_continuous_aggregate_policy(
            'telemetry_readings_1m',
            start_offset => INTERVAL '1 day',
            end_offset   => INTERVAL '1 minute',
            schedule_interval => INTERVAL '1 minute',
            if_not_exists => TRUE
        );
        """
    )


# ===========================================================================
# DOWNGRADE
# ===========================================================================
def downgrade() -> None:
    # Tirar continuous aggregate y políticas
    op.execute("DROP MATERIALIZED VIEW IF EXISTS telemetry_readings_1m CASCADE;")

    # Las políticas y la hypertable desaparecen al tirar la tabla
    op.drop_table("telemetry_readings")

    op.drop_table("audit_log")
    op.drop_table("media_assets")
    op.drop_table("alerts")
    op.drop_table("rule_executions")
    op.drop_table("rules")
    op.drop_table("commands")
    op.drop_table("actuators")
    op.drop_table("sensors")
    op.drop_table("devices")
    op.drop_table("zones")
    op.drop_table("farms")
    op.drop_table("sessions")
    op.drop_table("users")
    op.drop_table("organizations")

    # Sólo bajamos la extensión si la migración es la dueña; en general
    # dejamos la extensión para no afectar a otras bases en el cluster.
    # op.execute("DROP EXTENSION IF EXISTS timescaledb;")
