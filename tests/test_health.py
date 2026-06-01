"""Tests del endpoint `/health` y middleware básicos."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_returns_ok(client: AsyncClient) -> None:
    """`/health` responde 200 y reporta DB OK con el engine de test."""
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] is True
    assert body["env"] == "test"
    assert body["version"]


@pytest.mark.asyncio
async def test_health_includes_request_id_header(client: AsyncClient) -> None:
    """Toda respuesta lleva `x-request-id`."""
    response = await client.get("/health")
    assert "x-request-id" in {k.lower() for k in response.headers}
    assert response.headers["x-request-id"].startswith("req_")


@pytest.mark.asyncio
async def test_request_id_is_propagated_when_provided(client: AsyncClient) -> None:
    """Si el cliente manda `x-request-id`, el server lo respeta."""
    incoming = "req_abc123testing"
    response = await client.get("/health", headers={"x-request-id": incoming})
    assert response.headers["x-request-id"] == incoming
