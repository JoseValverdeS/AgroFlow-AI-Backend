"""Tests del CRUD /v1/zones (anidado a /v1/farms/{farmId}/zones)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

OWNER_PAYLOAD = {
    "email": "owner@agroz.com",
    "password": "ZoneSecret-1!",
    "fullName": "Owner",
    "organizationName": "Org Zones",
}


async def _bootstrap(client: AsyncClient) -> tuple[str, str]:
    """Devuelve (token, farm_id) listo para crear zonas."""
    reg = await client.post("/v1/auth/register", json=OWNER_PAYLOAD)
    token = reg.json()["accessToken"]
    farm = (await client.post(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Finca padre"},
    )).json()
    return token, farm["id"]


@pytest.mark.asyncio
async def test_list_zones_empty(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    resp = await client.get(
        f"/v1/farms/{farm_id}/zones",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_create_zone_minimal(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    resp = await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={"name": "Parcela A"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "Parcela A"
    assert body["status"] == "planning"
    assert body["farmId"] == farm_id


@pytest.mark.asyncio
async def test_create_zone_with_thresholds(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    resp = await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={
            "name": "Parcela rica",
            "crop_type": "tomato",
            "crop_variety": "Cherry Belle",
            "area_m2": 400,
            "plant_count": 250,
            "planting_date": "2026-04-01",
            "status": "growing",
            "dimensions": {
                "width_m": 20, "length_m": 20, "plant_spacing_m": 0.5
            },
            "thresholds": {
                "soil_moisture": {
                    "metric": "soil_moisture",
                    "unit": "%",
                    "enabled": True,
                    "criticalMin": 15, "idealMin": 30,
                    "idealMax": 70, "criticalMax": 85,
                },
            },
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["cropType"] == "tomato"
    assert body["dimensions"]["width_m"] == 20
    assert body["thresholds"]["soil_moisture"]["idealMin"] == 30


@pytest.mark.asyncio
async def test_threshold_order_validation(client: AsyncClient) -> None:
    """criticalMin > idealMin → 422."""
    token, farm_id = await _bootstrap(client)
    resp = await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "Bad",
            "thresholds": {
                "soil_moisture": {
                    "criticalMin": 90, "idealMin": 30,
                    "idealMax": 70, "criticalMax": 85,
                }
            },
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation.field_invalid"


@pytest.mark.asyncio
async def test_create_in_unknown_farm_returns_404(client: AsyncClient) -> None:
    token, _ = await _bootstrap(client)
    resp = await client.post(
        "/v1/farms/01900000-0000-7000-8000-000000000000/zones",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Z"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_patch_zone(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={"name": "P"},
    )).json()

    patched = await client.patch(
        f"/v1/zones/{zone['id']}",
        headers=headers,
        json={"status": "growing", "plant_count": 100},
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["status"] == "growing"
    assert body["plantCount"] == 100


@pytest.mark.asyncio
async def test_delete_zone_soft(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={"name": "P"},
    )).json()

    del_resp = await client.delete(
        f"/v1/zones/{zone['id']}", headers=headers
    )
    assert del_resp.status_code == 204

    get_resp = await client.get(
        f"/v1/zones/{zone['id']}", headers=headers
    )
    assert get_resp.status_code == 404


@pytest.mark.asyncio
async def test_multi_tenant_zone_isolation(client: AsyncClient) -> None:
    """Org A no debe poder tocar la zona de org B."""
    token_a, farm_a = await _bootstrap(client)
    zone_a = (await client.post(
        f"/v1/farms/{farm_a}/zones",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"name": "Mia"},
    )).json()

    # Otra org distinta
    reg_b = await client.post("/v1/auth/register", json={
        "email": "intruso@ajeno.com",
        "password": "Other-1234!",
        "fullName": "Intruso",
        "organizationName": "Org Ajena",
    })
    token_b = reg_b.json()["accessToken"]

    get_b = await client.get(
        f"/v1/zones/{zone_a['id']}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert get_b.status_code == 404
