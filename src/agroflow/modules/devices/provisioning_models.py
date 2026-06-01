"""Modelo ORM de provisioning de dispositivos.

`ProvisionedDevice`: codigo preasignado que un usuario reclama via QR.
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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from agroflow.core.db import Base, TimestampMixin, uuid_fk, uuid_pk

PROVISIONED_STATUSES: tuple[str, ...] = ("available", "claimed", "voided")


class ProvisionedDevice(Base, TimestampMixin):
    """Codigo unico preasignado para reclamar un dispositivo."""

    __tablename__ = "provisioned_devices"

    id: Mapped[uuid.UUID] = uuid_pk()
    claim_code: Mapped[str] = mapped_column(String(32), nullable=False)
    template_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("device_templates.id", ondelete="RESTRICT"),
        nullable=False,
    )
    batch_id: Mapped[uuid.UUID] = uuid_fk(nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="available", server_default="available"
    )

    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_by_user_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )
    claimed_by_org_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True,
    )
    device_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("devices.id", ondelete="SET NULL"), nullable=True,
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("claim_code", name="uq_provisioned_devices_claim_code"),
        CheckConstraint(
            "status IN ('available', 'claimed', 'voided')",
            name="ck_provisioned_devices_status_valid",
        ),
        Index("ix_provisioned_devices_batch", "batch_id"),
        Index("ix_provisioned_devices_status", "status"),
    )


__all__ = ["PROVISIONED_STATUSES", "ProvisionedDevice"]
