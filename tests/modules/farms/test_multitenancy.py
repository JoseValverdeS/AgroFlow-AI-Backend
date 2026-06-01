"""Tests de aislamiento multi-tenant.

El backend NUNCA debe permitir que un usuario de la org A acceda a
recursos de la org B — incluso conociendo los UUIDs. El test crea dos
orgs y verifica que los accesos cruzados devuelven 404 (no 403 — 404
evita filtrar la existencia del recurso).
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

ORG_A_PAYLOAD = {
    "email": "owner-a@mt.com",
    "password": "PwdA-12345!",
    "fullName": "Owner A",
    "organizationName": "Org A",
}

ORG_B_PAYLOAD = {
    "email": "owner-b@mt.com",
    "password": "PwdB-12345!",
    "fullName": "Owner B",
    "organizationName": "Org B",
}


async def _register_and_seed_farm(
    client: AsyncClient, payload: dict, farm_name: str
) -> tuple[str, str, str]:
    """Devuelve (token, farm_id, zone_id) para la org del payload."""
    reg = await client.post("/v1/auth/register", json=payload)
    assert reg.status_code == 201, reg.text
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}
    farm = (await client.post(
        "/v1/farms", headers=headers, json={"name": farm_name}
    )).json()
    zone = (await client.post(
        f"/v1/farms/{farm['id']}/zones",
        headers=headers,
        json={"name": f"Zone of {farm_name}"},
    )).json()
    return token, farm["id"], zone["id"]


@pytest.mark.asyncio
async def test_user_cannot_see_other_orgs_farm(client: AsyncClient) -> None:
    token_a, farm_a, _ = await _register_and_seed_farm(
        client, ORG_A_PAYLOAD, "Farm A"
    )
    token_b, _farm_b, _ = await _register_and_seed_farm(
        client, ORG_B_PAYLOAD, "Farm B"
    )

    # B intenta leer la farm de A
    resp = await client.get(
        f"/v1/farms/{farm_a}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_see_other_orgs_zone(client: AsyncClient) -> None:
    _token_a, _farm_a, zone_a = await _register_and_seed_farm(
        client, ORG_A_PAYLOAD, "Farm A"
    )
    token_b, _farm_b, _zone_b = await _register_and_seed_farm(
        client, ORG_B_PAYLOAD, "Farm B"
    )

    # B intenta leer la zone de A
    resp = await client.get(
        f"/v1/zones/{zone_a}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_dashboard_other_orgs_zone(
    client: AsyncClient,
) -> None:
    _token_a, _farm_a, zone_a = await _register_and_seed_farm(
        client, ORG_A_PAYLOAD, "Farm A"
    )
    token_b, _, _ = await _register_and_seed_farm(
        client, ORG_B_PAYLOAD, "Farm B"
    )

    resp = await client.get(
        f"/v1/zones/{zone_a}/dashboard",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_modify_other_orgs_zone(client: AsyncClient) -> None:
    _token_a, _farm_a, zone_a = await _register_and_seed_farm(
        client, ORG_A_PAYLOAD, "Farm A"
    )
    token_b, _, _ = await _register_and_seed_farm(
        client, ORG_B_PAYLOAD, "Farm B"
    )

    resp = await client.patch(
        f"/v1/zones/{zone_a}",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"name": "Hackeada"},
    )
    assert resp.status_code == 404

    resp = await client.delete(
        f"/v1/zones/{zone_a}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_user_can_list_only_own_farms(client: AsyncClient) -> None:
    token_a, _farm_a, _ = await _register_and_seed_farm(
        client, ORG_A_PAYLOAD, "Farm A"
    )
    token_b, _farm_b, _ = await _register_and_seed_farm(
        client, ORG_B_PAYLOAD, "Farm B"
    )

    a_list = (await client.get(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token_a}"},
    )).json()
    b_list = (await client.get(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token_b}"},
    )).json()

    assert len(a_list) == 1
    assert a_list[0]["name"] == "Farm A"
    assert len(b_list) == 1
    assert b_list[0]["name"] == "Farm B"
