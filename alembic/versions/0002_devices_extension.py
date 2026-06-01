"""devices extension (transport, role, meta, hardware_uid, template_id)

Anade columnas necesarias para Fase 2:
    - transport     : wifi | lora | ethernet | ble
    - role          : funcion operativa (sensors, irrigation, camera, ...)
    - meta_json     : metadata libre por device
    - hardware_uid  : identificador fisico unico global (MAC ESP32, serial Pi)
    - template_id   : FK a device_templates (nullable hasta migracion 0003)

Tambien refactoriza la unicidad de `serial`:
    - elimina UNIQUE(serial) global
    - crea UNIQUE(org_id, serial)  -- cada org maneja sus propios seriales
    - crea UNIQUE(hardware_uid)    -- el UID fisico SI es global

Revision ID: 0002_devices_extension
Revises: 0001_initial_schema
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_devices_extension"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # -- nuevas columnas en devices ----------------------------------------
    op.add_column(
        "devices",
        sa.Column(
            "transport",
            sa.String(length=16),
            nullable=False,
            server_default="wifi",
        ),
    )
    op.add_column("devices", sa.Column("role", sa.String(length=20), nullable=False, server_default="sensors"))
    op.add_column("devices", sa.Column("meta_json", postgresql.JSONB, nullable=True))
    op.add_column("devices", sa.Column("hardware_uid", postgresql.BYTEA, nullable=True))
    op.add_column("devices", sa.Column("template_id", postgresql.UUID(as_uuid=True), nullable=True))

    # -- check constraints --------------------------------------------------
    op.create_check_constraint(
        "ck_devices_transport_valid",
        "devices",
        "transport IN ('wifi','lora','ethernet','ble')",
    )
    op.create_check_constraint(
        "ck_devices_role_valid",
        "devices",
        "role IN ('camera','sensors','irrigation','automation','backup','multipurpose')",
    )

    # -- reemplazar UNIQUE(serial) global por UNIQUE(org_id, serial) -------
    op.drop_constraint("uq_devices_serial", "devices", type_="unique")
    op.create_unique_constraint(
        "uq_devices_org_id_serial",
        "devices",
        ["org_id", "serial"],
    )

    # -- UNIQUE(hardware_uid) -- siempre global -----------------------------
    op.create_unique_constraint(
        "uq_devices_hardware_uid",
        "devices",
        ["hardware_uid"],
    )

    # -- indices de busqueda ------------------------------------------------
    op.create_index("ix_devices_template_id", "devices", ["template_id"])
    op.create_index("ix_devices_hardware_uid", "devices", ["hardware_uid"])
    op.create_index("ix_devices_org_role", "devices", ["org_id", "role"])


def downgrade() -> None:
    op.drop_index("ix_devices_org_role", table_name="devices")
    op.drop_index("ix_devices_hardware_uid", table_name="devices")
    op.drop_index("ix_devices_template_id", table_name="devices")

    op.drop_constraint("uq_devices_hardware_uid", "devices", type_="unique")
    op.drop_constraint("uq_devices_org_id_serial", "devices", type_="unique")
    op.create_unique_constraint("uq_devices_serial", "devices", ["serial"])

    op.drop_constraint("ck_devices_role_valid", "devices", type_="check")
    op.drop_constraint("ck_devices_transport_valid", "devices", type_="check")

    op.drop_column("devices", "template_id")
    op.drop_column("devices", "hardware_uid")
    op.drop_column("devices", "meta_json")
    op.drop_column("devices", "role")
    op.drop_column("devices", "transport")
