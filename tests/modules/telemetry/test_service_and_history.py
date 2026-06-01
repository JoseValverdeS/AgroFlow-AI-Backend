"""Tests del flujo MQTT-message -> TelemetryService -> DB + endpoint history.

No usamos broker real: invocamos handle_reading() directo con bytes.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import Device, Sensor
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.identity.models import Organization
from agroflow.modules.telemetry.models import TelemetryReading
from agroflow.modules.telemetry.service import (
    Q_NO_TIME_SYNC,
    Q_OUT_OF_RANGE,
    TelemetryService,
)


async def _seed_org_with_sensor(
    db: AsyncSession,
    *,
    sensor_type: str = "air_temperature",
    unit: str = "C",
) -> tuple[Organization, Farm, Zone, Device, Sensor]:
    """Crea jerarquia minima org -> farm -> zone -> device -> sensor."""
    org = Organization(name=f"Org-{uuid.uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    farm = Farm(org_id=org.id, name="F1")
    db.add(farm)
    await db.flush()
    zone = Zone(farm_id=farm.id, name="Z1")
    db.add(zone)
    await db.flush()
    device = Device(
        org_id=org.id,
        serial=f"S-{uuid.uuid4().hex[:6]}",
        type="mcu",
        role="sensors",
        transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:12]}",
    )
    db.add(device)
    await db.flush()
    sensor = Sensor(
        device_id=device.id,
        zone_id=zone.id,
        sensor_type=sensor_type,
        unit=unit,
        name=f"{sensor_type} sensor",
    )
    db.add(sensor)
    await db.flush()
    await db.commit()
    return org, farm, zone, device, sensor


def _topic_for(org_id, farm_id, zone_id, sensor_id) -> str:
    return f"agroflow/{org_id.hex}/{farm_id.hex}/{zone_id.hex}/{sensor_id.hex}/reading"


@pytest.mark.asyncio
async def test_handle_reading_persists_value(db_session: AsyncSession) -> None:
    org, farm, zone, _device, sensor = await _seed_org_with_sensor(db_session)

    svc = TelemetryService()
    payload = json.dumps({"ts": 1747680000, "v": 23.4, "u": "C", "q": 0}).encode()
    topic = _topic_for(org.id, farm.id, zone.id, sensor.id)

    await svc.handle_reading(db_session, topic=topic, payload_raw=payload)

    rows = (
        await db_session.execute(
            select(TelemetryReading).where(TelemetryReading.sensor_id == sensor.id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].value_num == 23.4
    assert rows[0].quality_flag == 0


@pytest.mark.asyncio
async def test_handle_reading_ts_zero_sets_no_sync_flag(
    db_session: AsyncSession,
) -> None:
    org, farm, zone, _, sensor = await _seed_org_with_sensor(db_session)
    svc = TelemetryService()
    payload = json.dumps({"ts": 0, "v": 22.0, "u": "C"}).encode()
    topic = _topic_for(org.id, farm.id, zone.id, sensor.id)

    await svc.handle_reading(db_session, topic=topic, payload_raw=payload)
    rows = (
        await db_session.execute(
            select(TelemetryReading).where(TelemetryReading.sensor_id == sensor.id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].quality_flag & Q_NO_TIME_SYNC


@pytest.mark.asyncio
async def test_handle_reading_out_of_range_sets_flag(
    db_session: AsyncSession,
) -> None:
    org, farm, zone, _, sensor = await _seed_org_with_sensor(db_session)
    svc = TelemetryService()
    # air_temperature: rango [-40..85]. 150 out-of-range.
    payload = json.dumps({"ts": 1747680000, "v": 150.0, "u": "C"}).encode()
    topic = _topic_for(org.id, farm.id, zone.id, sensor.id)

    await svc.handle_reading(db_session, topic=topic, payload_raw=payload)
    row = (
        await db_session.execute(
            select(TelemetryReading).where(TelemetryReading.sensor_id == sensor.id)
        )
    ).scalar_one()
    assert row.quality_flag & Q_OUT_OF_RANGE


@pytest.mark.asyncio
async def test_handle_reading_unknown_sensor_is_silent(
    db_session: AsyncSession,
) -> None:
    svc = TelemetryService()
    fake = uuid.uuid4()
    topic = f"agroflow/{uuid.uuid4().hex}/{uuid.uuid4().hex}/{uuid.uuid4().hex}/{fake.hex}/reading"
    payload = json.dumps({"ts": 1747680000, "v": 1.0}).encode()
    # No debe crashear ni persistir
    await svc.handle_reading(db_session, topic=topic, payload_raw=payload)
    rows = (
        await db_session.execute(select(TelemetryReading))
    ).scalars().all()
    assert len(rows) == 0


@pytest.mark.asyncio
async def test_handle_reading_cross_org_rejected(
    db_session: AsyncSession,
) -> None:
    """Si el org_id del topic no coincide con el del device, descartar."""
    org, farm, zone, _, sensor = await _seed_org_with_sensor(db_session)
    svc = TelemetryService()
    # Reemplazar org_id por uno random en el topic
    bad_topic = f"agroflow/{uuid.uuid4().hex}/{farm.id.hex}/{zone.id.hex}/{sensor.id.hex}/reading"
    payload = json.dumps({"ts": 1747680000, "v": 1.0}).encode()
    await svc.handle_reading(db_session, topic=bad_topic, payload_raw=payload)
    rows = (
        await db_session.execute(select(TelemetryReading))
    ).scalars().all()
    assert len(rows) == 0


@pytest.mark.asyncio
async def test_endpoint_history_raw(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """E2E con datos sembrados en DB + GET /v1/telemetry/history."""
    # Registrar un usuario para tener token de la misma org
    reg = await client.post("/v1/auth/register", json={
        "email": "tele@org.com", "password": "Strong-1234!",
        "fullName": "T", "organizationName": "Org Tele",
    })
    token = reg.json()["accessToken"]
    org_id = uuid.UUID(reg.json()["user"]["orgId"])

    # Sembrar Farm -> Zone -> Device -> Sensor de esa misma org
    farm = Farm(org_id=org_id, name="F")
    db_session.add(farm)
    await db_session.flush()
    zone = Zone(farm_id=farm.id, name="Z")
    db_session.add(zone)
    await db_session.flush()
    device = Device(
        org_id=org_id,
        serial=f"X-{uuid.uuid4().hex[:6]}",
        type="mcu", role="sensors", transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:12]}",
    )
    db_session.add(device)
    await db_session.flush()
    sensor = Sensor(
        device_id=device.id, zone_id=zone.id,
        sensor_type="air_temperature", unit="C",
    )
    db_session.add(sensor)
    await db_session.flush()

    # Insertar 3 readings
    now = datetime.now(UTC)
    for i, v in enumerate([20.0, 21.0, 22.0]):
        await db_session.execute(
            insert(TelemetryReading).values(
                ts=now.replace(microsecond=0).replace(second=i),
                sensor_id=sensor.id,
                zone_id=zone.id,
                value_num=v,
                value_json=None,
                quality_flag=0,
            )
        )
    await db_session.commit()

    resp = await client.get(
        f"/v1/telemetry/history?zone_id={zone.id}&bucket=raw",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()
    assert len(items) == 3
    vals = sorted([item["value"] for item in items])
    assert vals == [20.0, 21.0, 22.0]


@pytest.mark.asyncio
async def test_endpoint_latest_returns_sensors_with_optional_value(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await client.post("/v1/auth/register", json={
        "email": "tele2@org.com", "password": "Strong-1234!",
        "fullName": "T", "organizationName": "Org Tele 2",
    })
    token = reg.json()["accessToken"]
    org_id = uuid.UUID(reg.json()["user"]["orgId"])

    farm = Farm(org_id=org_id, name="F"); db_session.add(farm); await db_session.flush()
    zone = Zone(farm_id=farm.id, name="Z"); db_session.add(zone); await db_session.flush()
    device = Device(
        org_id=org_id, serial=f"Y-{uuid.uuid4().hex[:6]}",
        type="mcu", role="sensors", transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:12]}",
    )
    db_session.add(device); await db_session.flush()
    sensor = Sensor(
        device_id=device.id, zone_id=zone.id,
        sensor_type="humidity", unit="%RH",
    )
    db_session.add(sensor); await db_session.flush()
    await db_session.commit()

    # Sin readings primero: debe devolver el sensor con lastValue=None
    resp = await client.get(
        f"/v1/telemetry/latest?zone_id={zone.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["sensorType"] == "humidity"
    assert items[0]["lastValue"] is None
