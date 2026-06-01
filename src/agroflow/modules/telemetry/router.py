"""Endpoints REST de telemetry: history y latest."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.api.errors import ApiError, ErrorCode
from agroflow.modules.telemetry.repository import TelemetryRepository
from agroflow.modules.telemetry.schemas import (
    Bucket,
    SensorLatestOut,
    TelemetryPointOut,
)

# Toleramos hasta 31 dias por query (proteccion vs scans gigantes).
MAX_WINDOW_DAYS = 31


def get_telemetry_repo() -> TelemetryRepository:
    return TelemetryRepository()


RepoDep = Annotated[TelemetryRepository, Depends(get_telemetry_repo)]

router = APIRouter(prefix="/v1/telemetry", tags=["telemetry"])


@router.get("/history", response_model=list[TelemetryPointOut])
async def get_history(
    user: CurrentUser,
    db: DbDep,
    repo: RepoDep,
    zone_id: Annotated[uuid.UUID, Query()],
    bucket: Annotated[Bucket, Query()] = "5m",
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
) -> list[TelemetryPointOut]:
    """Histórico de lecturas de una zona, bucketizado.

    `bucket` ∈ {raw, 1m, 5m, 1h, 1d}. Default: 5m.
    `from`/`to` ISO-8601 UTC. Si faltan, default: ultimas 24h.
    """
    # Validar org → zone → org
    sensors = await repo.list_sensors_in_zone(
        db, zone_id=zone_id, org_id=user.org_id
    )
    if not sensors:
        # Si la zona existe pero no tiene sensores devolvemos [].
        # Si la zona no existe / no es de tu org, mismo resultado (no revelar).
        return []

    now = datetime.now(UTC)
    ts_to = to or now
    ts_from = from_ or (ts_to - timedelta(hours=24))
    if ts_from >= ts_to:
        raise ApiError(
            status_code=422,
            code=ErrorCode.VALIDATION_FIELD_INVALID,
            message="`from` debe ser anterior a `to`.",
        )
    if (ts_to - ts_from).days > MAX_WINDOW_DAYS:
        raise ApiError(
            status_code=422,
            code=ErrorCode.VALIDATION_FIELD_INVALID,
            message=f"Ventana máxima de {MAX_WINDOW_DAYS} días.",
        )

    sensor_ids = [s.id for s in sensors]
    rows = await repo.history(
        db, sensor_ids=sensor_ids, ts_from=ts_from, ts_to=ts_to, bucket=bucket
    )

    # Convertir a TelemetryPointOut (ts puede ser str en SQLite buckets)
    out: list[TelemetryPointOut] = []
    for r in rows:
        raw_ts = r["ts"]
        if isinstance(raw_ts, str):
            raw_ts = datetime.fromisoformat(raw_ts).replace(tzinfo=UTC)
        out.append(
            TelemetryPointOut(
                ts=raw_ts,
                sensor_id=r["sensor_id"] if isinstance(r["sensor_id"], uuid.UUID) else uuid.UUID(str(r["sensor_id"])),
                value_num=r.get("value_num"),
                value_json=r.get("value_json"),
                quality_flag=r.get("quality_flag", 0),
                min_v=r.get("min_v"),
                max_v=r.get("max_v"),
                count=r.get("count"),
            )
        )
    return out


@router.get("/latest", response_model=list[SensorLatestOut])
async def get_latest(
    user: CurrentUser,
    db: DbDep,
    repo: RepoDep,
    zone_id: Annotated[uuid.UUID, Query()],
) -> list[SensorLatestOut]:
    """Última lectura por sensor de una zona."""
    sensors = await repo.list_sensors_in_zone(
        db, zone_id=zone_id, org_id=user.org_id
    )
    if not sensors:
        return []

    sensor_ids = [s.id for s in sensors]
    latest_map = await repo.latest_per_sensor(db, sensor_ids=sensor_ids)

    out: list[SensorLatestOut] = []
    for s in sensors:
        info = latest_map.get(s.id)
        out.append(
            SensorLatestOut(
                sensor_id=s.id,
                sensor_type=s.sensor_type,
                unit=s.unit,
                last_ts=info["ts"] if info else None,
                last_value=info.get("value_num") if info else None,
                last_value_json=info.get("value_json") if info else None,
            )
        )
    return out


__all__ = ["get_telemetry_repo", "router"]
