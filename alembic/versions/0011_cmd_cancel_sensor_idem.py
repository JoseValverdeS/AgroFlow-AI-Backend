"""Auditoria de cancelacion de commands + idempotency-key en sensors.

Aditiva y reversible. Da soporte a:
  - DELETE /v1/commands/{id}: columnas cancelled_at / cancelled_by /
    cancellation_reason para registrar quien y por que cancelo (el CHECK que
    permite status='cancelled' ya lo agrego la migracion 0008).
  - POST /v1/devices/{id}/sensors: columna sensors.idempotency_key para
    deduplicar reintentos con el header Idempotency-Key (mismo patron que
    commands.idempotency_key).

Revision ID: 0011_cmd_cancel_sensor_idem
Revises: 0010_devices_mqtt_password_hash

(El id se mantiene <= 32 chars porque alembic_version.version_num es
varchar(32).)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_cmd_cancel_sensor_idem"
down_revision: str | None = "0010_devices_mqtt_password_hash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- commands: auditoria de cancelacion ---
    op.add_column(
        "commands",
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "commands",
        sa.Column(
            "cancelled_by", postgresql.UUID(as_uuid=True), nullable=True
        ),
    )
    op.add_column(
        "commands",
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        "fk_commands_cancelled_by_users",
        "commands",
        "users",
        ["cancelled_by"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- sensors: idempotency-key ---
    op.add_column(
        "sensors",
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
    )
    op.create_index(
        "ix_sensors_idempotency_key", "sensors", ["idempotency_key"]
    )


def downgrade() -> None:
    op.drop_index("ix_sensors_idempotency_key", table_name="sensors")
    op.drop_column("sensors", "idempotency_key")

    op.drop_constraint(
        "fk_commands_cancelled_by_users", "commands", type_="foreignkey"
    )
    op.drop_column("commands", "cancellation_reason")
    op.drop_column("commands", "cancelled_by")
    op.drop_column("commands", "cancelled_at")
