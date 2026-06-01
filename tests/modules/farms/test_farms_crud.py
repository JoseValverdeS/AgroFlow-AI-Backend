"""Tests end-to-end del CRUD /v1/farms.

Cubre: lista, crea, lee, edita, borra (soft-delete) y enforcement
multi-tenant (no podes ver fincas de otra org).
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

OWNER_PAYLOAD = {
    "email": "owner@finca-norte.com",
    "password": "SuperSecret-123!",
    "fullName": "Owner Norte",
    "organizationName": "Finca del Norte",
}

OTHER_OWNER_PAYLOAD = {
    "email": "owner@finca-sur.com",
    "password": "OtherSecret-123!",
    "fullName": "Owner Sur",
    "organizationName": "Finca del Sur",
}


async def _register_and_token(client: AsyncClient, payload: dict) -> str:
    resp = await client.post("/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["accessToken"]


@pytest.mark.asyncio
async def test_list_farms_empty_initially(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    resp = await client.get(
        "/v1/farms", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_create_farm_and_appears_in_list(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    headers = {"Authorization": f"Bearer {token}"}

    create_resp = await client.post(
        "/v1/farms",
        headers=headers,
        json={
            "name": "Lote norte",
            "location_lat": -12.04,
            "location_lon": -77.03,
            "area_m2": 5000,
            "notes": "Tomates y lechugas",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    body = create_resp.json()
    assert body["name"] == "Lote norte"
    assert body["areaM2"] == 5000
    assert body["orgId"]
    assert body["id"]
    farm_id = body["id"]

    list_resp = await client.get("/v1/farms", headers=headers)
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["id"] == farm_id


@pytest.mark.asyncio
async def test_get_farm_by_id(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    headers = {"Authorization": f"Bearer {token}"}
    created = (await client.post(
        "/v1/farms", headers=headers, json={"name": "Lote A"}
    )).json()

    resp = await client.get(f"/v1/farms/{created['id']}", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["name"] == "Lote A"


@pytest.mark.asyncio
async def test_get_unknown_farm_returns_404(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    resp = await client.get(
        "/v1/farms/01900000-0000-7000-8000-000000000000",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


@pytest.mark.asyncio
async def test_patch_farm(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    headers = {"Authorization": f"Bearer {token}"}
    created = (await client.post(
        "/v1/farms", headers=headers, json={"name": "Original"}
    )).json()

    resp = await client.patch(
        f"/v1/farms/{created['id']}",
        headers=headers,
        json={"name": "Cambiado", "notes": "Una nota"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Cambiado"
    assert body["notes"] == "Una nota"


@pytest.mark.asyncio
async def test_delete_farm_soft(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    headers = {"Authorization": f"Bearer {token}"}
    created = (await client.post(
        "/v1/farms", headers=headers, json={"name": "ToDelete"}
    )).json()

    # delete
    del_resp = await client.delete(
        f"/v1/farms/{created['id']}", headers=headers
    )
    assert del_resp.status_code == 204

    # get debe dar 404 (soft-delete oculta)
    get_resp = await client.get(
        f"/v1/farms/{created['id']}", headers=headers
    )
    assert get_resp.status_code == 404

    # list debe ser vacio
    list_resp = await client.get("/v1/farms", headers=headers)
    assert list_resp.json() == []


@pytest.mark.asyncio
async def test_multi_tenant_isolation(client: AsyncClient) -> None:
    """Owner A no puede ver / editar / borrar fincas del owner B."""
    token_a = await _register_and_token(client, OWNER_PAYLOAD)
    token_b = await _register_and_token(client, OTHER_OWNER_PAYLOAD)

    # A crea una finca
    farm_a = (await client.post(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"name": "Finca de A"},
    )).json()

    # B lista: no debe ver nada
    list_b = await client.get(
        "/v1/farms", headers={"Authorization": f"Bearer {token_b}"}
    )
    assert list_b.json() == []

    # B intenta leer la finca de A: 404 (no revela existencia)
    get_b = await client.get(
        f"/v1/farms/{farm_a['id']}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert get_b.status_code == 404

    # B intenta editar: 404
    patch_b = await client.patch(
        f"/v1/farms/{farm_a['id']}",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"name": "Hackeado"},
    )
    assert patch_b.status_code == 404

    # B intenta borrar: 404
    del_b = await client.delete(
        f"/v1/farms/{farm_a['id']}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert del_b.status_code == 404


@pytest.mark.asyncio
async def test_validation_error_on_bad_lat(client: AsyncClient) -> None:
    token = await _register_and_token(client, OWNER_PAYLOAD)
    resp = await client.post(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "X", "location_lat": 999},  # fuera de rango
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation.field_invalid"


@pytest.mark.asyncio
async def test_create_farm_requires_auth(client: AsyncClient) -> None:
    resp = await client.post("/v1/farms", json={"name": "Sin token"})
    assert resp.status_code == 401
