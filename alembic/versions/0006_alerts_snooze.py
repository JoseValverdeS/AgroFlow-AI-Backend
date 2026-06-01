"""alerts: snooze + indice de dedup

- alerts.snoozed_until  : si > now, la regla queda muda hasta esa hora.
- ix_alerts_zone_category_created: para dedup rapido por (zone, category).

Revision ID: 0006_alerts_snooze
Revises: 0005_rules_source
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_alerts_snooze"
down_revision: str | None = "0005_rules_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "alerts",
        sa.Column(
            "snoozed_until",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_alerts_zone_category_created",
        "alerts",
        ["zone_id", "category", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_alerts_zone_category_created", table_name="alerts")
    op.drop_column("alerts", "snoozed_until")
