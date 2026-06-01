"""Modelos ORM del módulo `media` (v1, opcional).

Tabla:
    - media_assets : video, foto, snapshot generados por una cámara.

Sólo definimos la tabla para que la base de datos esté lista. La lógica
real (integración con MediaMTX) llega en v1.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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

MEDIA_KINDS: tuple[str, ...] = ("video", "image", "snapshot", "stream")


class MediaAsset(Base, TimestampMixin):
    """Asset multimedia generado por una cámara."""

    __tablename__ = "media_assets"

    id: Mapped[uuid.UUID] = uuid_pk()
    camera_device_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("devices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    zone_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
    )

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('video', 'image', 'snapshot', 'stream')",
            name="kind_valid",
        ),
        CheckConstraint(
            "duration_s IS NULL OR duration_s >= 0",
            name="duration_nonneg",
        ),
        Index("ix_media_assets_camera_started", "camera_device_id", "started_at"),
    )
