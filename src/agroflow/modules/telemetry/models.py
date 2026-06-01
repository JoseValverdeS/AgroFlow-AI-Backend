"""Modelo ORM del módulo `telemetry`.

Tabla:
    - telemetry_readings : hypertable TimescaleDB con lecturas de sensores.

Diseño:
    - PK compuesta `(ts, sensor_id)` para que TimescaleDB pueda particionar.
      TimescaleDB requiere que la columna de tiempo (`ts`) forme parte de la
      PK o de un UNIQUE constraint si la tabla los tiene.
    - `received_at` lo rellena el suscriptor MQTT (no la Pi) → robustez ante
      relojes desincronizados (TODO §23 resuelto: confiamos en `ts` para
      orden lógico, en `received_at` para auditoría).
    - `value_num` para series numéricas; `value_json` para multi-valor.
    - `quality_flag` permite marcar lecturas dudosas (filtros en queries).

La promoción a hypertable y políticas de compresión / retención /
continuous aggregates se aplican en la migración inicial (§7.2).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    PrimaryKeyConstraint,
    SmallInteger,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agroflow.core.db import Base, uuid_fk
from agroflow.core.time import utcnow


class TelemetryReading(Base):
    """Una lectura puntual de un sensor.

    NOTA: esta tabla se promueve a *hypertable* en la migración inicial.
    No definir `created_at`/`updated_at`: la dimensión temporal es `ts`.
    """

    __tablename__ = "telemetry_readings"

    # Tiempo del evento (lo manda la Pi en el payload MQTT, en epoch seconds).
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    sensor_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("sensors.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # zone_id se desnormaliza para queries rápidas por zona sin join.
    zone_id: Mapped[uuid.UUID | None] = uuid_fk(
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
    )

    value_num: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    quality_flag: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
    )

    __table_args__ = (
        # PK compuesta — incluye `ts` (requisito de TimescaleDB para
        # constraints UNIQUE en hypertables).
        PrimaryKeyConstraint("ts", "sensor_id", name="pk_telemetry_readings"),
        # Al menos uno de value_num / value_json debe existir.
        CheckConstraint(
            "value_num IS NOT NULL OR value_json IS NOT NULL",
            name="value_present",
        ),
        # Quality flag razonable (0 = ok; >0 reservados; <0 inválidos).
        CheckConstraint(
            "quality_flag >= 0",
            name="quality_flag_nonneg",
        ),
        # Índices recomendados por el blueprint §7.1
        Index(
            "ix_telemetry_readings_zone_ts",
            "zone_id",
            "ts",
            postgresql_using="btree",
        ),
        Index(
            "ix_telemetry_readings_sensor_ts",
            "sensor_id",
            "ts",
            postgresql_using="btree",
        ),
    )
