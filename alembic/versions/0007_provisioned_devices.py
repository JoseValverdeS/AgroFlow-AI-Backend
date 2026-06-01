"""provisioned_devices: codigos preasignados para claim por QR

Cada fila representa un dispositivo "pre-fabricado": tiene un template
asignado, un codigo unico que va impreso en el QR del aparato, y un
estado:
  - available : esperando ser reclamado.
  - claimed   : un usuario lo reclamo, esta vinculado a un Device.
  - voided    : el batch fue invalidado (no se reclamara).

Workflow:
  1. Admin crea un batch con N codigos (todos available).
  2. Las etiquetas se imprimen y se aplican a los aparatos en fabrica.
  3. Usuario final abre app, escanea QR, hace POST /v1/devices/claim
     con su claim_code. El backend valida, crea Device + Sensors,
     genera mqtt creds y marca este registro claimed.

Revision ID: 0007_provisioned_devices
Revises: 0006_alerts_snooze
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "0007_provisioned_devices"
down_revision: str | None = "0006_alerts_snooze"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now_default() -> sa.text:
    return sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "provisioned_devices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("claim_code", sa.String(length=32), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="available"),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("claimed_by_org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_now_default()),
        sa.UniqueConstraint("claim_code", name="uq_provisioned_devices_claim_code"),
        sa.ForeignKeyConstraint(
            ["template_id"], ["device_templates.id"],
            name="fk_provisioned_devices_template",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["claimed_by_user_id"], ["users.id"],
            name="fk_provisioned_devices_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["claimed_by_org_id"], ["organizations.id"],
            name="fk_provisioned_devices_org",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"],
            name="fk_provisioned_devices_device",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('available', 'claimed', 'voided')",
            name="ck_provisioned_devices_status_valid",
        ),
    )
    op.create_index(
        "ix_provisioned_devices_batch", "provisioned_devices", ["batch_id"]
    )
    op.create_index(
        "ix_provisioned_devices_status", "provisioned_devices", ["status"]
    )


def downgrade() -> None:
    op.drop_index("ix_provisioned_devices_status", table_name="provisioned_devices")
    op.drop_index("ix_provisioned_devices_batch", table_name="provisioned_devices")
    op.drop_table("provisioned_devices")
