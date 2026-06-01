"""Tests de PATCH /v1/me."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

REGISTER_PAYLOAD = {
    "email": "owner@me-test.com",
    "password": "MeSecret-123!",
    "fullName": "Original Name",
    "organizationName": "Me Test Org",
}


@pytest.mark.asyncio
async def test_patch_me_updates_full_name(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    assert reg.status_code == 201, reg.text
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.patch(
        "/v1/me", headers=headers, json={"fullName": "New Name"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fullName"] == "New Name"
    assert body["email"] == REGISTER_PAYLOAD["email"]
    assert body["role"] == "owner"


@pytest.mark.asyncio
async def test_patch_me_empty_body_is_noop(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.patch("/v1/me", headers=headers, json={})
    assert resp.status_code == 200
    assert resp.json()["fullName"] == "Original Name"


@pytest.mark.asyncio
async def test_patch_me_requires_auth(client: AsyncClient) -> None:
    resp = await client.patch("/v1/me", json={"fullName": "Hacker"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_patch_me_ignores_unknown_fields(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}

    resp = await client.patch(
        "/v1/me",
        headers=headers,
        json={"fullName": "OK", "role": "admin", "email": "x@y.com"},
    )
    # Pydantic ignores extra fields by default (extra="ignore" via config inheritance).
    # role/email no deben cambiar.
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["fullName"] == "OK"
    assert body["role"] == "owner"
    assert body["email"] == REGISTER_PAYLOAD["email"]
