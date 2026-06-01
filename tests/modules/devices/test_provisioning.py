"""Tests del flujo provisioning batch + claim."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import DeviceTemplate

OWNER = {
    "email": "owner@org-prov.com",
    "password": "ProvSecret-1!",
    "fullName": "Owner",
    "organizationName": "Org Prov",
}


async def _bootstrap(client: AsyncClient, db_session: AsyncSession) -> tuple[str, str]:
    """Crea owner + un device template preset. Devuelve (token, template_id)."""
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]
    tpl_id = uuid.uuid4()
    await db_session.execute(
        insert(DeviceTemplate).values(
            id=tpl_id,
            org_id=None,
            vendor="Seeed",
            model_code="xiao-esp32c3-soil",
            display_name="XIAO ESP32-C3 + Soil",
            device_kind="mcu",
            hardware_json={"connectivity": ["wifi"]},
            peripherals_json={},
            suggested_roles=[],
            sensor_blueprint={
                "default_sensors": [
                    {"sensor_type": "soil_moisture", "unit": "%", "name": "H"},
                ]
            },
            is_preset=True,
            is_active=True,
        )
    )
    await db_session.commit()
    return token, str(tpl_id)


@pytest.mark.asyncio
async def test_create_batch_returns_codes(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, tpl_id = await _bootstrap(client, db_session)
    resp = await client.post(
        "/v1/provisioning/batches",
        headers={"Authorization": f"Bearer {token}"},
        json={"template_id": tpl_id, "count": 5},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["count"] == 5
    assert len(body["items"]) == 5
    # Cada code tiene formato AGR-XXXX-XXXX
    for item in body["items"]:
        assert item["claimCode"].startswith("AGR-")
        assert item["status"] == "available"
        assert item["templateId"] == tpl_id


@pytest.mark.asyncio
async def test_claim_device_succeeds(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, tpl_id = await _bootstrap(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    batch = (await client.post(
        "/v1/provisioning/batches", headers=headers,
        json={"template_id": tpl_id, "count": 1},
    )).json()
    code = batch["items"][0]["claimCode"]

    claim = await client.post(
        "/v1/devices/claim", headers=headers,
        json={"claim_code": code, "name": "Mi dispositivo"},
    )
    assert claim.status_code == 201, claim.text
    body = claim.json()
    assert body["device"]["name"] == "Mi dispositivo"
    assert body["device"]["templateId"] == tpl_id
    assert body["mqttUsername"].startswith("dev_")
    assert len(body["mqttPassword"]) >= 30
    assert len(body["sensors"]) == 1


@pytest.mark.asyncio
async def test_double_claim_rejected(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, tpl_id = await _bootstrap(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    batch = (await client.post(
        "/v1/provisioning/batches", headers=headers,
        json={"template_id": tpl_id, "count": 1},
    )).json()
    code = batch["items"][0]["claimCode"]

    first = await client.post(
        "/v1/devices/claim", headers=headers, json={"claim_code": code},
    )
    assert first.status_code == 201

    second = await client.post(
        "/v1/devices/claim", headers=headers, json={"claim_code": code},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "conflict"


@pytest.mark.asyncio
async def test_unknown_claim_code_404(
    client: AsyncClient, db_session: AsyncSession,
) -> None:
    token, _tpl = await _bootstrap(client, db_session)
    resp = await client.post(
        "/v1/devices/claim",
        headers={"Authorization": f"Bearer {token}"},
        json={"claim_code": "AGR-XXXX-YYYY"},
    )
    assert resp.status_code == 404
