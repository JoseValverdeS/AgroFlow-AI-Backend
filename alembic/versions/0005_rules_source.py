"""rules: discriminar reglas system vs user

Anade la columna `source` a `rules` para distinguir reglas auto-generadas
desde `zones.thresholds_json` (`source='system'`) de las creadas a mano
por el usuario (`source='user'`).

Las reglas `system` se regeneran automaticamente cada vez que cambia
el `thresholds_json` de la zona. Las `user` solo se tocan via el CRUD.

Revision ID: 0005_rules_source
Revises: 0004_zones_rich_fields
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_rules_source"
down_revision: str | None = "0004_zones_rich_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "rules",
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            server_default="user",
        ),
    )
    op.create_check_constraint(
        "ck_rules_source_valid",
        "rules",
        "source IN ('user', 'system')",
    )
    op.create_index(
        "ix_rules_zone_source_kind",
        "rules",
        ["zone_id", "source", "kind"],
    )


def downgrade() -> None:
    op.drop_index("ix_rules_zone_source_kind", table_name="rules")
    op.drop_constraint("ck_rules_source_valid", "rules", type_="check")
    op.drop_column("rules", "source")
