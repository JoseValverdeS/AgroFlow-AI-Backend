"""Tests de endpoints adicionales de devices:
- POST /v1/devices/{id}/rotate-credentials

(Los tests de POST /v1/devices/{id}/sensors viven en
tests/integration/test_device_add_sensor.py, donde se siembra el catalogo
sensor_types necesario para la validacion de tipo/unit.)
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import DeviceTemplate

OWNER = {
    "email": "owner@dev-extras.com",
    "password": "ExtraSecret-1!",
    "fullName": "Owner Extra",
    "organizationName": "Dev Extras Org",
}


async def _bootstrap_device(
    client: AsyncClient, db_session: AsyncSession
) -> tuple[str, str]:
    """Crea owner + template + reclama device. Devuelve (token, device_id)."""
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}

    tpl_id = uuid.uuid4()
    await db_session.execute(
        insert(DeviceTemplate).values(
            id=tpl_id,
            org_id=None,
            vendor="Generic",
            model_code="extras-test",
            display_name="Extras Test Template",
            device_kind="mcu",
            hardware_json={"connectivity": ["wifi"]},
            peripherals_json={},
            suggested_roles=[],
            sensor_blueprint={"default_sensors": []},
            is_preset=True,
            is_active=True,
        )
    )
    await db_session.commit()

    batch = (await client.post(
        "/v1/provisioning/batches",
        headers=headers,
        json={"template_id": str(tpl_id), "count": 1},
    )).json()
    code = batch["items"][0]["claimCode"]
    claim = (await client.post(
        "/v1/devices/claim", headers=headers, json={"claim_code": code}
    )).json()
    return token, claim["device"]["id"]


@pytest.mark.asyncio
async def test_rotate_credentials_returns_new_password(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, device_id = await _bootstrap_device(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.post(
        f"/v1/devices/{device_id}/rotate-credentials", headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deviceId"] == device_id
    assert body["mqttUsername"].startswith("dev_")
    assert len(body["mqttPassword"]) >= 30
    assert "rotatedAt" in body


@pytest.mark.asyncio
async def test_rotate_credentials_404_for_unknown_device(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _device_id = await _bootstrap_device(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    fake = "00000000-0000-7000-8000-000000000000"
    resp = await client.post(
        f"/v1/devices/{fake}/rotate-credentials", headers=headers
    )
    assert resp.status_code == 404
