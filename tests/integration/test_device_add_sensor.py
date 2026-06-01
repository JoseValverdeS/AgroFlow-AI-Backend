"""Tests de integracion de POST /v1/devices/{device_id}/sensors.

Casos:
  - Happy path con sensor_type valido y unit canonical.
  - Unit alias aceptado (ej. "C" para air_temperature con canonical "°C").
  - sensor_type inexistente -> 422 sensor.invalid_type.
  - unit que no matchea canonical ni alias -> 422 sensor.unit_mismatch.
  - Device de otra org -> 404.
  - zone_id de otra org -> 404.
  - Rol viewer -> 403.
  - Mismo Idempotency-Key con body identico -> 201 con el mismo sensor.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.security import create_access_token
from agroflow.modules.devices.models import Device, SensorType
from agroflow.modules.identity.models import User

pytestmark = pytest.mark.asyncio


async def _register(client: AsyncClient, *, email: str, org: str) -> dict:
    reg = await client.post(
        "/v1/auth/register",
        json={
            "email": email,
            "password": "AddSensor-1!",
            "fullName": "Owner",
            "organizationName": org,
        },
    )
    assert reg.status_code == 201, reg.text
    return reg.json()


async def _mk_device(db: AsyncSession, *, org_id: uuid.UUID) -> Device:
    dev = Device(
        org_id=org_id,
        serial=f"SER-{uuid.uuid4().hex[:8]}",
        type="pi",
        role="multipurpose",
        transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:10]}",
        status="online",
    )
    db.add(dev)
    await db.flush()
    return dev


async def _seed_sensor_types(db: AsyncSession) -> None:
    db.add_all([
        SensorType(
            code="soil_moisture", display_name="Humedad suelo",
            category="soil", value_kind="num", unit_canonical="%",
            unit_aliases=[],
        ),
        SensorType(
            code="air_temperature", display_name="Temp aire",
            category="environmental", value_kind="num",
            unit_canonical="°C", unit_aliases=["C", "degC"],
        ),
    ])
    await db.flush()


async def test_add_sensor_happy_path(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@a.dev", org="Add Org A")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {reg['accessToken']}"}
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers,
        json={"sensor_type": "soil_moisture", "unit": "%", "name": "Sonda N"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["sensorType"] == "soil_moisture"
    assert body["unit"] == "%"
    assert body["name"] == "Sonda N"
    assert body["deviceId"] == str(dev.id)
    assert body["sensorTypeId"] is not None
    assert body["zoneId"] is None
    assert "createdAt" in body


async def test_add_sensor_unit_alias_accepted(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@alias.dev", org="Alias Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {reg['accessToken']}"}
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers,
        json={"sensor_type": "air_temperature", "unit": "C"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["unit"] == "C"


async def test_add_sensor_invalid_type_422(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@inv.dev", org="Inv Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {reg['accessToken']}"}
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers,
        json={"sensor_type": "no_existe", "unit": "%"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "sensor.invalid_type"


async def test_add_sensor_unit_mismatch_422(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@um.dev", org="UM Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {reg['accessToken']}"}
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers,
        json={"sensor_type": "soil_moisture", "unit": "kPa"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "sensor.unit_mismatch"


async def test_add_sensor_device_other_org_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg_a = await _register(client, email="a@o.dev", org="Org Owner A")
    org_a = uuid.UUID(reg_a["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_a)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    reg_b = await _register(client, email="b@o.dev", org="Org Intruso B")
    headers_b = {"Authorization": f"Bearer {reg_b['accessToken']}"}
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers_b,
        json={"sensor_type": "soil_moisture", "unit": "%"},
    )
    assert resp.status_code == 404


async def test_add_sensor_zone_other_org_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@zo.dev", org="Zone Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {reg['accessToken']}"}
    fake_zone = "00000000-0000-7000-8000-000000000000"
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers=headers,
        json={"sensor_type": "soil_moisture", "unit": "%", "zone_id": fake_zone},
    )
    assert resp.status_code == 404


async def test_add_sensor_viewer_role_403(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@viewer.dev", org="Viewer Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    viewer = User(
        org_id=org_id, email="viewer@viewer.dev", password_hash="x",
        role="viewer", status="active", full_name="Viewer",
    )
    db_session.add(viewer)
    await db_session.flush()
    await db_session.commit()

    token, _ = create_access_token(
        user_id=viewer.id, org_id=org_id, role="viewer"
    )
    resp = await client.post(
        f"/v1/devices/{dev.id}/sensors",
        headers={"Authorization": f"Bearer {token}"},
        json={"sensor_type": "soil_moisture", "unit": "%"},
    )
    assert resp.status_code == 403


async def test_add_sensor_idempotency_same_body_returns_same_sensor(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@idem.dev", org="Idem Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await _seed_sensor_types(db_session)
    await db_session.commit()

    headers = {
        "Authorization": f"Bearer {reg['accessToken']}",
        "Idempotency-Key": str(uuid.uuid4()),
    }
    body = {"sensor_type": "soil_moisture", "unit": "%", "name": "Idem"}
    r1 = await client.post(f"/v1/devices/{dev.id}/sensors", headers=headers, json=body)
    r2 = await client.post(f"/v1/devices/{dev.id}/sensors", headers=headers, json=body)
    assert r1.status_code == 201, r1.text
    assert r2.status_code == 201, r2.text
    assert r1.json()["id"] == r2.json()["id"]
