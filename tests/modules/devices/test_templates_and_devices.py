"""Tests del CRUD /v1/device-templates y /v1/devices."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import DeviceTemplate

OWNER = {
    "email": "owner@org-devices.com",
    "password": "DeviceSecret-1!",
    "fullName": "Owner",
    "organizationName": "Org Devices",
}


async def _bootstrap_owner_with_template(
    client: AsyncClient, db_session: AsyncSession
) -> tuple[str, str]:
    """Registra usuario + siembra un device_template preset (porque las
    migraciones 0003 no corren en tests SQLite, los seeds no existen).
    Devuelve (token, template_id)."""
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]

    # Sembramos UN template preset a mano (los tests no aplican migraciones).
    tpl_id = uuid.uuid4()
    await db_session.execute(
        insert(DeviceTemplate).values(
            id=tpl_id,
            org_id=None,
            vendor="Seeed",
            model_code="xiao-esp32c3-bme280",
            display_name="XIAO ESP32-C3 + BME280",
            device_kind="mcu",
            hardware_json={"boardModel": "XIAO ESP32-C3", "connectivity": ["wifi"]},
            peripherals_json={"sensors": [], "actuators": [], "cameras": []},
            suggested_roles=[],  # SQLite TEXT, no array real
            sensor_blueprint={
                "default_sensors": [
                    {"sensor_type": "air_temperature", "unit": "C", "name": "T"},
                    {"sensor_type": "humidity", "unit": "%RH", "name": "HR"},
                ]
            },
            is_preset=True,
            is_active=True,
        )
    )
    await db_session.commit()
    return token, str(tpl_id)


# ====================================================== DEVICE-TEMPLATES


@pytest.mark.asyncio
async def test_list_templates_includes_presets(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    resp = await client.get(
        "/v1/device-templates",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    items = resp.json()
    assert any(t["id"] == tpl_id for t in items)
    assert items[0]["isPreset"] is True


@pytest.mark.asyncio
async def test_create_custom_template(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _ = await _bootstrap_owner_with_template(client, db_session)
    resp = await client.post(
        "/v1/device-templates",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "vendor": "Custom",
            "model_code": "my-board-v1",
            "display_name": "My Custom Board",
            "device_kind": "mcu",
            "hardware_json": {"foo": "bar"},
            "peripherals_json": {},
            "suggested_roles": ["sensors"],
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["isPreset"] is False
    assert body["orgId"] is not None


@pytest.mark.asyncio
async def test_patch_preset_is_forbidden(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    resp = await client.patch(
        f"/v1/device-templates/{tpl_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"display_name": "Hackeado"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "permission.denied"


# ====================================================== DEVICES


@pytest.mark.asyncio
async def test_register_device_creates_sensors_and_returns_creds(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    resp = await client.post(
        "/v1/devices/register",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "serial": "xiao-PE-0001",
            "hardware_uid_hex": "A4:CF:12:3B:8E:F0",
            "template_id": tpl_id,
            "name": "Nodo invernadero norte",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["device"]["serial"] == "xiao-PE-0001"
    assert body["device"]["type"] == "mcu"
    assert body["device"]["role"] == "sensors"  # default desde template
    assert body["device"]["hardwareUidHex"] == "A4:CF:12:3B:8E:F0"
    # Credenciales devueltas una sola vez
    assert body["mqttUsername"].startswith("dev_")
    assert len(body["mqttPassword"]) >= 30
    # 2 sensores derivados del blueprint
    assert len(body["sensors"]) == 2
    types = {s["sensorType"] for s in body["sensors"]}
    assert types == {"air_temperature", "humidity"}


@pytest.mark.asyncio
async def test_register_device_rejects_duplicate_hardware_uid(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    common = {
        "hardware_uid_hex": "A4:CF:12:3B:8E:F0",
        "template_id": tpl_id,
    }
    first = await client.post(
        "/v1/devices/register", headers=headers,
        json={**common, "serial": "ser-001"},
    )
    assert first.status_code == 201
    second = await client.post(
        "/v1/devices/register", headers=headers,
        json={**common, "serial": "ser-002"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "device.hardware_uid_in_use"


@pytest.mark.asyncio
async def test_register_device_rejects_duplicate_serial_in_org(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    first = await client.post(
        "/v1/devices/register", headers=headers,
        json={
            "serial": "DUP-001",
            "hardware_uid_hex": "A4:CF:12:3B:8E:F0",
            "template_id": tpl_id,
        },
    )
    assert first.status_code == 201
    second = await client.post(
        "/v1/devices/register", headers=headers,
        json={
            "serial": "DUP-001",
            "hardware_uid_hex": "A4:CF:12:3B:8E:F1",  # distinto uid
            "template_id": tpl_id,
        },
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "device.serial_in_use"


@pytest.mark.asyncio
async def test_register_device_with_unknown_template(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _ = await _bootstrap_owner_with_template(client, db_session)
    resp = await client.post(
        "/v1/devices/register",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "serial": "ser-xxx",
            "hardware_uid_hex": "A4:CF:12:3B:8E:F0",
            "template_id": str(uuid.uuid4()),
        },
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_and_get_device(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, tpl_id = await _bootstrap_owner_with_template(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    reg = (await client.post(
        "/v1/devices/register", headers=headers,
        json={
            "serial": "ser-test",
            "hardware_uid_hex": "A4:CF:12:3B:8E:FF",
            "template_id": tpl_id,
        },
    )).json()

    list_resp = await client.get("/v1/devices", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    get_resp = await client.get(
        f"/v1/devices/{reg['device']['id']}", headers=headers
    )
    assert get_resp.status_code == 200
    assert get_resp.json()["mqttUsername"] == reg["mqttUsername"]
