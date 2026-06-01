"""Modelos ORM del módulo `alerts`.

Tabla:
    - alerts : eventos de alerta con severidad, ack y resolución.

Las "AlertRules" son `Rule` con `kind = 'alert'` (vive en irrigation/models.py),
así no duplicamos modelo de reglas.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agroflow.core.db import (
    Base,
    TimestampMixin,
    uuid_fk,
    uuid_pk,
)

ALERT_SEVERITIES: tuple[str, ...] = ("low", "med", "high", "critical")
ALERT_STATUSES: tuple[str, ...] = ("open", "acked", "resolved")


class Alert(Base, TimestampMixin):
    """Una alerta activa o histórica."""

    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = uuid_pk()

    zone_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("zones.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # FK opcional a la regla que la disparó (puede ser una alerta manual).
    rule_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("rules.id", ondelete="SET NULL"),
        nullable=True,
    )

    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Estado derivado a partir de timestamps; se mantiene materializado para
    # facilitar índices y filtros.
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="open",
        server_default="open",
    )

    ack_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ack_by: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_by: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Si > now(), la categoria queda silenciada (no se generan dupes).
    snoozed_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "severity IN ('low', 'med', 'high', 'critical')",
            name="severity_valid",
        ),
        CheckConstraint(
            "status IN ('open', 'acked', 'resolved')",
            name="status_valid",
        ),
        # Coherencia: si está resuelta, debe tener resolved_at; si está
        # acked, debe tener ack_at.
        CheckConstraint(
            "(status <> 'resolved') OR (resolved_at IS NOT NULL)",
            name="resolved_requires_ts",
        ),
        CheckConstraint(
            "(status <> 'acked') OR (ack_at IS NOT NULL)",
            name="acked_requires_ts",
        ),
        Index("ix_alerts_zone_created", "zone_id", "created_at"),
        Index("ix_alerts_status_severity", "status", "severity"),
        Index("ix_alerts_zone_category_created", "zone_id", "category", "created_at"),
    )
