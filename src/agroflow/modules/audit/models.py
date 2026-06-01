"""Modelo ORM del módulo `audit`.

Tabla `audit_log`: append-only. La API no expone PATCH/DELETE.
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
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agroflow.core.db import Base, uuid_fk, uuid_pk
from agroflow.core.time import utcnow

ACTOR_TYPES: tuple[str, ...] = ("user", "device", "system")


class AuditLog(Base):
    """Una entrada inmutable en la bitácora de auditoría."""

    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # actor_id es UUID generic — apunta a User o Device según actor_type.
    # No usamos FK para mantener `audit_log` desacoplado y resistente a
    # borrados de actores.
    actor_id: Mapped[uuid.UUID | None] = uuid_fk(nullable=True)

    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = uuid_fk(nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)

    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    payload_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    ip: Mapped[str | None] = mapped_column(INET, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('user', 'device', 'system')",
            name="actor_type_valid",
        ),
        Index("ix_audit_log_org_ts", "org_id", "ts"),
        Index("ix_audit_log_entity", "entity", "entity_id"),
        Index("ix_audit_log_actor", "actor_type", "actor_id"),
    )
