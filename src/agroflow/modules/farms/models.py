"""Modelos ORM del módulo `farms`.

Tablas:
    - farms : finca. Pertenece a una organización.
    - zones : parcela / unidad de control dentro de una finca.

Multi-tenant por `org_id` (en `farms`) y derivado vía FK en `zones`.
Soft-delete activo en ambas (decisión §23 del blueprint).

Nota histórica: en una versión previa la tabla se llamaba `fields` y la
clase `Field`. Se renombró a `farms` / `Farm` para alinear DB + URL
pública (`/v1/farms`) + tipo TS del frontend (`Farm`). Ver
`docs/frontend-alignment.md §2`.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    Float,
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
    from agroflow.modules.identity.models import Organization


ZONE_STATUSES: tuple[str, ...] = ("planning", "growing", "harvesting", "fallow")


class Farm(Base, TimestampMixin, SoftDeleteMixin):
    """Finca. Agrupa zonas (parcelas) de control."""

    __tablename__ = "farms"

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # Geolocalización: usamos lat/lon como `double precision`. Si más adelante
    # se requiere PostGIS, se migra el par a una columna `geography(Point)`.
    location_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    area_m2: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    organization: Mapped[Organization] = relationship(
        "Organization", back_populates="farms", lazy="raise"
    )
    zones: Mapped[list[Zone]] = relationship(
        "Zone",
        back_populates="farm",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        Index("ix_farms_org_name", "org_id", "name"),
        CheckConstraint(
            "area_m2 IS NULL OR area_m2 >= 0",
            name="area_m2_nonneg",
        ),
        CheckConstraint(
            "location_lat IS NULL OR (location_lat BETWEEN -90 AND 90)",
            name="lat_range",
        ),
        CheckConstraint(
            "location_lon IS NULL OR (location_lon BETWEEN -180 AND 180)",
            name="lon_range",
        ),
    )


class Zone(Base, TimestampMixin, SoftDeleteMixin):
    """Parcela: unidad de control a la que se asocian sensores, actuadores y reglas."""

    __tablename__ = "zones"

    id: Mapped[uuid.UUID] = uuid_pk()
    farm_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("farms.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # `crop_type` libre por decisión §23. Validado en API con Pydantic /
    # catálogos de la app. Migrar a enum cuando madure el set de cultivos.
    crop_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    crop_variety: Mapped[str | None] = mapped_column(String(120), nullable=True)
    area_m2: Mapped[float | None] = mapped_column(Float, nullable=True)
    plant_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="planning", server_default="planning"
    )
    dimensions_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # ThresholdMap del frontend: {<sensor_type>: {criticalMin, idealMin, idealMax, criticalMax, enabled, unit}}
    thresholds_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    farm: Mapped[Farm] = relationship(
        "Farm", back_populates="zones", lazy="raise"
    )

    __table_args__ = (
        Index("ix_zones_farm_name", "farm_id", "name"),
        CheckConstraint(
            "area_m2 IS NULL OR area_m2 >= 0",
            name="area_m2_nonneg",
        ),
        CheckConstraint(
            "plant_count IS NULL OR plant_count >= 0",
            name="plant_count_nonneg",
        ),
        CheckConstraint(
            "status IN ('planning','growing','harvesting','fallow')",
            name="status_valid",
        ),
    )
