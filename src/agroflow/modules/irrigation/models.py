"""Modelos ORM del módulo `irrigation`.

Tablas:
    - rules            : reglas (riego o alerta) asociadas a una zona.
    - rule_executions  : evidencia de cada evaluación de una regla.
    - commands         : comandos a actuadores con trazabilidad completa.

Decisiones:
    - `rules` lleva soft-delete (decisión §23).
    - `commands` siempre se persiste ANTES de publicar a MQTT — la fila es
      la fuente de verdad para auditoría aunque el broker pierda el mensaje.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agroflow.core.db import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    uuid_fk,
    uuid_pk,
)

if TYPE_CHECKING:
    pass

RULE_KINDS: tuple[str, ...] = ("irrigation", "alert")
RULE_SOURCES: tuple[str, ...] = ("user", "system")
COMMAND_SOURCES: tuple[str, ...] = ("manual", "rule", "edge")
COMMAND_ACTIONS: tuple[str, ...] = ("on", "off", "pulse")
COMMAND_STATUSES: tuple[str, ...] = (
    "queued", "dispatched", "ack", "failed", "expired", "cancelled",
)
RULE_EXEC_RESULTS: tuple[str, ...] = ("triggered", "skipped", "error")


class Rule(Base, TimestampMixin, SoftDeleteMixin):
    """Regla evaluada en servidor (ventanas, histéresis, alertas).

    `spec_json` contiene el detalle (validado en API con discriminated unions
    sobre Pydantic — §11.2). Se mantiene laxo en DB para permitir evolución.
    """

    __tablename__ = "rules"

    id: Mapped[uuid.UUID] = uuid_pk()
    zone_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("zones.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="user", server_default="user"
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    priority: Mapped[int] = mapped_column(
        Integer, nullable=False, default=100, server_default="100"
    )

    spec_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    executions: Mapped[list[RuleExecution]] = relationship(
        "RuleExecution",
        back_populates="rule",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('irrigation', 'alert')",
            name="kind_valid",
        ),
        CheckConstraint(
            "source IN ('user', 'system')",
            name="source_valid",
        ),
        Index("ix_rules_zone_enabled_kind", "zone_id", "enabled", "kind"),
        Index("ix_rules_zone_source_kind", "zone_id", "source", "kind"),
    )


class RuleExecution(Base):
    """Evidencia de una ejecución de regla.

    No usa TimestampMixin porque tiene su propia `started_at` / `ended_at`.
    """

    __tablename__ = "rule_executions"

    id: Mapped[uuid.UUID] = uuid_pk()
    rule_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("rules.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    result: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Si la ejecución disparó un comando, lo encadenamos.
    command_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("commands.id", ondelete="SET NULL"),
        nullable=True,
    )

    rule: Mapped[Rule] = relationship(
        "Rule", back_populates="executions", lazy="raise"
    )

    __table_args__ = (
        CheckConstraint(
            "result IN ('triggered', 'skipped', 'error')",
            name="result_valid",
        ),
        Index("ix_rule_executions_rule_started", "rule_id", "started_at"),
    )


class Command(Base):
    """Comando a un actuador. Auditado de extremo a extremo.

    Ciclo de vida: `queued → dispatched → ack | failed | expired`.
    """

    __tablename__ = "commands"

    id: Mapped[uuid.UUID] = uuid_pk()

    zone_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("zones.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    actuator_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("actuators.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    source: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ack_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="queued",
        server_default="queued",
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Idempotency-Key (header HTTP) — opcional, para deduplicar reintentos.
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Cancelacion explicita (DELETE /v1/commands/{id}). Migracion 0011.
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_by: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "source IN ('manual', 'rule', 'edge')",
            name="source_valid",
        ),
        CheckConstraint(
            "action IN ('on', 'off', 'pulse')",
            name="action_valid",
        ),
        CheckConstraint(
            "status IN ('queued', 'dispatched', 'ack', 'failed', 'expired', 'cancelled')",
            name="status_valid",
        ),
        CheckConstraint(
            "duration_s IS NULL OR (duration_s >= 1 AND duration_s <= 3600)",
            name="duration_range",
        ),
        Index(
            "ix_commands_zone_requested",
            "zone_id",
            "requested_at",
        ),
        Index("ix_commands_status", "status"),
    )
