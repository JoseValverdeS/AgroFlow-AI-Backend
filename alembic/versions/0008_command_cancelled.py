"""Agrega 'cancelled' al CHECK constraint de commands.status

Permite que el endpoint `DELETE /v1/commands/{id}` (cancelar comando
queued/dispatched) escriba `cancelled` sin violar el constraint
`ck_commands_status_valid`.

El nombre real del constraint en Postgres es `ck_commands_status_valid`
porque la naming convention configurada en core/db.py es
`ck_%(table_name)s_%(constraint_name)s` y el modelo lo declara con
`name="status_valid"`.

Revision ID: 0008_command_cancelled
Revises: 0007_provisioned_devices
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op


revision: str = "0008_command_cancelled"
down_revision: str | None = "0007_provisioned_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_CONSTRAINT_NAME = "ck_commands_status_valid"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT_NAME, "commands", type_="check")
    op.create_check_constraint(
        "status_valid",
        "commands",
        "status IN ('queued', 'dispatched', 'ack', 'failed', 'expired', 'cancelled')",
    )


def downgrade() -> None:
    # Si hay filas con status='cancelled' al hacer downgrade fallaria el
    # ADD constraint. Las migramos primero a 'failed' preservando el
    # error='cancelled_by_user' que ya esta en la columna.
    op.execute(
        "UPDATE commands SET status='failed' WHERE status='cancelled'"
    )
    op.drop_constraint(_CONSTRAINT_NAME, "commands", type_="check")
    op.create_check_constraint(
        "status_valid",
        "commands",
        "status IN ('queued', 'dispatched', 'ack', 'failed', 'expired')",
    )
