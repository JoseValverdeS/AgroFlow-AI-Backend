"""Tests del CRUD de irrigation rules."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import Actuator, Device

OWNER = {
    "email": "owner@irr.com",
    "password": "IrrSecret-1!",
    "fullName": "Owner Irr",
    "organizationName": "Org Irr",
}


async def _bootstrap_zone_with_actuator(
    client: AsyncClient, db_session: AsyncSession
) -> tuple[str, str, str]:
    """Devuelve (token, zone_id, actuator_id)."""
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]
    org_id = reg.json()["user"]["orgId"]
    headers = {"Authorization": f"Bearer {token}"}
    farm = (await client.post(
        "/v1/farms", headers=headers, json={"name": "Finca riego"}
    )).json()
    zone = (await client.post(
        f"/v1/farms/{farm['id']}/zones",
        headers=headers,
        json={"name": "Z riego"},
    )).json()

    # Seed device + actuator directo en DB
    device = Device(
        org_id=uuid.UUID(org_id),
        serial="SER-IRR-1",
        type="mcu",
        role="irrigation",
        transport="wifi",
        mqtt_username="dev_irr_seed1234",
    )
    db_session.add(device)
    await db_session.flush()
    actuator = Actuator(
        device_id=device.id,
        zone_id=uuid.UUID(zone["id"]),
        actuator_type="valve",
        channel=0,
    )
    db_session.add(actuator)
    await db_session.commit()
    return token, zone["id"], str(actuator.id)


@pytest.mark.asyncio
async def test_create_irrigation_rule_succeeds(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, zone_id, actuator_id = await _bootstrap_zone_with_actuator(
        client, db_session
    )
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.post(
        f"/v1/zones/{zone_id}/irrigation-rules",
        headers=headers,
        json={
            "name": "Riego si seco",
            "spec": {
                "trigger": {
                    "sensor_type": "soil_moisture",
                    "operator": "lt",
                    "threshold": 30.0,
                    "window_s": 300,
                },
                "action": {
                    "actuator_id": actuator_id,
                    "action": "pulse",
                    "duration_s": 300,
                },
                "cooldown_s": 1800,
            },
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["kind"] == "irrigation"
    assert body["source"] == "user"
    assert body["enabled"] is True
    assert body["spec"]["trigger"]["threshold"] == 30.0


@pytest.mark.asyncio
async def test_create_irrigation_rule_rejects_pulse_without_duration(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, zone_id, actuator_id = await _bootstrap_zone_with_actuator(
        client, db_session
    )
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.post(
        f"/v1/zones/{zone_id}/irrigation-rules",
        headers=headers,
        json={
            "name": "Riego pulse sin duracion",
            "spec": {
                "trigger": {
                    "sensor_type": "soil_moisture",
                    "operator": "lt",
                    "threshold": 30.0,
                },
                "action": {
                    "actuator_id": actuator_id,
                    "action": "pulse",
                    # duration_s ausente
                },
            },
        },
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_irrigation_rule_actuator_must_belong_to_zone(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, zone_id, _actuator_id = await _bootstrap_zone_with_actuator(
        client, db_session
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Actuator inventado (no esta en la org)
    fake_actuator = "00000000-0000-7000-8000-000000000000"
    resp = await client.post(
        f"/v1/zones/{zone_id}/irrigation-rules",
        headers=headers,
        json={
            "name": "Riego con actuator fantasma",
            "spec": {
                "trigger": {
                    "sensor_type": "soil_moisture",
                    "operator": "lt",
                    "threshold": 30.0,
                },
                "action": {
                    "actuator_id": fake_actuator,
                    "action": "on",
                },
            },
        },
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_and_delete_irrigation_rule(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, zone_id, actuator_id = await _bootstrap_zone_with_actuator(
        client, db_session
    )
    headers = {"Authorization": f"Bearer {token}"}

    create = await client.post(
        f"/v1/zones/{zone_id}/irrigation-rules",
        headers=headers,
        json={
            "name": "Para borrar",
            "spec": {
                "trigger": {
                    "sensor_type": "soil_moisture",
                    "operator": "lt",
                    "threshold": 25.0,
                },
                "action": {
                    "actuator_id": actuator_id,
                    "action": "on",
                },
            },
        },
    )
    assert create.status_code == 201
    rule_id = create.json()["id"]

    listing = await client.get(
        f"/v1/zones/{zone_id}/irrigation-rules", headers=headers
    )
    assert listing.status_code == 200
    assert len(listing.json()) == 1

    deletion = await client.delete(
        f"/v1/irrigation-rules/{rule_id}", headers=headers
    )
    assert deletion.status_code == 204

    listing2 = await client.get(
        f"/v1/zones/{zone_id}/irrigation-rules", headers=headers
    )
    assert listing2.json() == []
