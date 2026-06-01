"""Agrega columna devices.mqtt_password_hash en formato Mosquitto.

Mosquitto guarda passwords con el formato:
    $7$<iterations>$<salt_b64>$<pbkdf2_sha512_b64>

Almacenar el hash en DB nos permite renderizar el `passwords` file de
Mosquitto desde el backend en cualquier momento (endpoint admin) o que
mosquitto-go-auth consulte directamente. Hoy NO se sincroniza
automaticamente; lo deja el operador via scp del archivo renderizado.

NULL por defecto: los devices anteriores a esta migracion quedan sin
hash y su credencial se debe rotar para inicializarlo.

Revision ID: 0010_devices_mqtt_password_hash
Revises: 0009_continuous_aggregates
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0010_devices_mqtt_password_hash"
down_revision: str | None = "0009_continuous_aggregates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column(
            "mqtt_password_hash",
            sa.String(length=200),
            nullable=True,
            comment=(
                "Hash formato Mosquitto ($7$iterations$salt$hash). "
                "Se rellena al registrar el device y al rotate-credentials. "
                "NULL = device pre-migracion 0010; rotar para inicializar."
            ),
        ),
    )


def downgrade() -> None:
    op.drop_column("devices", "mqtt_password_hash")
