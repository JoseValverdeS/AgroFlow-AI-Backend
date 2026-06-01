"""Continuous aggregates extra para buckets 5m, 1h, 1d.

La migracion 0001 ya creo telemetry_readings_1m (continuous aggregate
desde la raw cada minuto). El repository expone buckets de 1m, 5m, 1h
y 1d via /v1/telemetry/history, pero solo el 1m tiene aggregate
precomputado; los demas se calculan ad-hoc desde la hypertable raw
(lenta cuando el rango incluye porciones comprimidas).

Esta migracion agrega los aggregates faltantes con sus refresh policies.
Diseno simple: cada uno se construye desde la raw (no jerarquico). Para
volumenes pequenos / medios es suficiente.

  - telemetry_readings_5m  : refresh cada 5 min, ventana 7 dias
  - telemetry_readings_1h  : refresh cada 1 hora, ventana 30 dias
  - telemetry_readings_1d  : refresh cada 1 dia, ventana 365 dias

Revision ID: 0009_continuous_aggregates
Revises: 0008_command_cancelled
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op


revision: str = "0009_continuous_aggregates"
down_revision: str | None = "0008_command_cancelled"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_VIEWS = [
    (
        "telemetry_readings_5m",
        "5 minutes",
        "INTERVAL '7 days'",
        "INTERVAL '5 minutes'",
        "INTERVAL '5 minutes'",
    ),
    (
        "telemetry_readings_1h",
        "1 hour",
        "INTERVAL '30 days'",
        "INTERVAL '1 hour'",
        "INTERVAL '1 hour'",
    ),
    (
        "telemetry_readings_1d",
        "1 day",
        "INTERVAL '365 days'",
        "INTERVAL '1 day'",
        "INTERVAL '1 day'",
    ),
]


def upgrade() -> None:
    for name, bucket_size, start_offset, end_offset, schedule in _VIEWS:
        op.execute(
            f"""
            CREATE MATERIALIZED VIEW IF NOT EXISTS {name}
            WITH (timescaledb.continuous) AS
            SELECT
                sensor_id,
                zone_id,
                time_bucket('{bucket_size}', ts) AS bucket,
                avg(value_num) AS avg_value,
                min(value_num) AS min_value,
                max(value_num) AS max_value,
                count(*)       AS n
            FROM telemetry_readings
            WHERE value_num IS NOT NULL
            GROUP BY sensor_id, zone_id, bucket
            WITH NO DATA;
            """
        )
        op.execute(
            f"""
            SELECT add_continuous_aggregate_policy(
                '{name}',
                start_offset => {start_offset},
                end_offset   => {end_offset},
                schedule_interval => {schedule},
                if_not_exists => TRUE
            );
            """
        )


def downgrade() -> None:
    for name, *_rest in reversed(_VIEWS):
        op.execute(f"DROP MATERIALIZED VIEW IF EXISTS {name} CASCADE;")
