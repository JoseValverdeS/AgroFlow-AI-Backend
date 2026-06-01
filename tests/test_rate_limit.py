"""Test del rate limiter en endpoints sensibles."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_register_rate_limited_after_5(client: AsyncClient) -> None:
    """El sexto register desde la misma IP debe devolver 429."""
    base = {
        "password": "ABCabc-123!",
        "fullName": "RL",
    }
    statuses = []
    for i in range(6):
        resp = await client.post(
            "/v1/auth/register",
            json={
                **base,
                "email": f"rl{i}@example.com",
                "organizationName": f"Org RL {i}",
            },
        )
        statuses.append(resp.status_code)
    # Los primeros 5 deben ser 201; el sexto 429.
    assert statuses[:5] == [201] * 5
    assert statuses[5] == 429


@pytest.mark.asyncio
async def test_rate_limit_response_shape(client: AsyncClient) -> None:
    """La respuesta 429 sigue el shape canonico de error."""
    base = {"password": "ABCabc-123!", "fullName": "X"}
    last = None
    for i in range(6):
        last = await client.post(
            "/v1/auth/register",
            json={
                **base,
                "email": f"rs{i}@example.com",
                "organizationName": f"Org RS {i}",
            },
        )
    assert last.status_code == 429
    body = last.json()
    assert body["error"]["code"] == "rate_limit.exceeded"
    assert "retry_in_s" in body["error"]["details"]
