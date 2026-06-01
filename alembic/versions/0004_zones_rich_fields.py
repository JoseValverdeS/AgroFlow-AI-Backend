"""zones: enriquecimiento de campos para el frontend

Anade columnas que el frontend ya tipa pero la DB no tenia:

- crop_variety     : variedad del cultivo (texto libre, ej "Cherry Belle")
- plant_count      : numero estimado de plantas en la parcela
- planting_date    : fecha de siembra (date, sin hora)
- status           : planning | growing | harvesting | fallow
- dimensions_json  : {width_m, length_m, plant_spacing_m}
- thresholds_json  : ThresholdMap del frontend (4 puntos por metrica)

`thresholds_json` es la fuente para auto-generar reglas `system` en
Fase 4 (rules.kind='alert', source='system').

Revision ID: 0004_zones_rich_fields
Revises: 0003_catalogs
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_zones_rich_fields"
down_revision: str | None = "0003_catalogs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("zones", sa.Column("crop_variety", sa.String(length=120), nullable=True))
    op.add_column("zones", sa.Column("plant_count", sa.Integer(), nullable=True))
    op.add_column("zones", sa.Column("planting_date", sa.Date(), nullable=True))
    op.add_column(
        "zones",
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="planning",
        ),
    )
    op.add_column("zones", sa.Column("dimensions_json", postgresql.JSONB, nullable=True))
    op.add_column("zones", sa.Column("thresholds_json", postgresql.JSONB, nullable=True))

    op.create_check_constraint(
        "ck_zones_status_valid",
        "zones",
        "status IN ('planning','growing','harvesting','fallow')",
    )
    op.create_check_constraint(
        "ck_zones_plant_count_nonneg",
        "zones",
        "plant_count IS NULL OR plant_count >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_zones_plant_count_nonneg", "zones", type_="check")
    op.drop_constraint("ck_zones_status_valid", "zones", type_="check")
    op.drop_column("zones", "thresholds_json")
    op.drop_column("zones", "dimensions_json")
    op.drop_column("zones", "status")
    op.drop_column("zones", "planting_date")
    op.drop_column("zones", "plant_count")
    op.drop_column("zones", "crop_variety")
