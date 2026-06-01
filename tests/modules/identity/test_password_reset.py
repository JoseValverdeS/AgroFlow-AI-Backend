"""Tests del flujo de password reset.

El backend NUNCA debe revelar si el email existe (contra enumeracion).
Por eso el endpoint siempre devuelve 204, exista o no el usuario.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

REGISTER_PAYLOAD = {
    "email": "owner@reset-test.com",
    "password": "PwdSecret-123!",
    "fullName": "Reset Owner",
    "organizationName": "Reset Org",
}


@pytest.mark.asyncio
async def test_password_reset_returns_204_for_existing_email(
    client: AsyncClient,
) -> None:
    await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    resp = await client.post(
        "/v1/auth/password-reset",
        json={"email": REGISTER_PAYLOAD["email"]},
    )
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_password_reset_returns_204_for_unknown_email(
    client: AsyncClient,
) -> None:
    """No revela enumeracion: el unknown devuelve igual 204."""
    resp = await client.post(
        "/v1/auth/password-reset",
        json={"email": "nope@nowhere.com"},
    )
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_password_reset_invalid_email_format(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/auth/password-reset", json={"email": "not-an-email"}
    )
    assert resp.status_code == 422
