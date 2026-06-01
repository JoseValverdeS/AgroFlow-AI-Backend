"""Tests end-to-end de los endpoints de auth.

Cubre el camino que la app móvil va a recorrer realmente:
register → login → /me → refresh → logout → /me (debe fallar).
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

REGISTER_PAYLOAD = {
    "email": "owner@finca-norte.com",
    "password": "SuperSecret-123!",
    "fullName": "Operador Norte",
    "organizationName": "Finca del Norte",
}


@pytest.mark.asyncio
async def test_register_creates_owner_and_returns_tokens(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["accessToken"]
    assert body["refreshToken"]
    assert body["expiresAt"]
    user = body["user"]
    assert user["email"] == REGISTER_PAYLOAD["email"]
    assert user["role"] == "owner"
    assert user["fullName"] == "Operador Norte"
    assert user["orgId"]
    assert user["farmIds"] == []  # org recién creada, sin fincas


@pytest.mark.asyncio
async def test_register_rejects_duplicate_email(client: AsyncClient) -> None:
    first = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    assert first.status_code == 201

    second_payload = {**REGISTER_PAYLOAD, "organizationName": "Otra Finca"}
    second = await client.post("/v1/auth/register", json=second_payload)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "auth.email_taken"


@pytest.mark.asyncio
async def test_login_happy_path(client: AsyncClient) -> None:
    await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    response = await client.post(
        "/v1/auth/login",
        json={"email": REGISTER_PAYLOAD["email"], "password": REGISTER_PAYLOAD["password"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accessToken"]
    assert body["refreshToken"]
    assert body["user"]["email"] == REGISTER_PAYLOAD["email"]


@pytest.mark.asyncio
async def test_login_invalid_password(client: AsyncClient) -> None:
    await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    response = await client.post(
        "/v1/auth/login",
        json={"email": REGISTER_PAYLOAD["email"], "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_credentials"


@pytest.mark.asyncio
async def test_login_unknown_email_does_not_reveal_existence(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/auth/login",
        json={"email": "nobody@unknown-domain.com", "password": "doesnt-matter"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_credentials"


@pytest.mark.asyncio
async def test_me_requires_token(client: AsyncClient) -> None:
    response = await client.get("/v1/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.not_authenticated"


@pytest.mark.asyncio
async def test_me_with_valid_token(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    token = reg.json()["accessToken"]

    response = await client.get(
        "/v1/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["email"] == REGISTER_PAYLOAD["email"]
    assert body["role"] == "owner"


@pytest.mark.asyncio
async def test_me_rejects_malformed_token(client: AsyncClient) -> None:
    response = await client.get(
        "/v1/me", headers={"Authorization": "Bearer garbage"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] in {
        "auth.invalid_token",
        "auth.token_expired",
    }


@pytest.mark.asyncio
async def test_refresh_rotates_token(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    refresh = reg.json()["refreshToken"]

    response = await client.post(
        "/v1/auth/refresh", json={"refreshToken": refresh}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accessToken"]
    assert body["refreshToken"]
    # El refresh nuevo es distinto del viejo
    assert body["refreshToken"] != refresh


@pytest.mark.asyncio
async def test_refresh_reuse_is_rejected(client: AsyncClient) -> None:
    """Usar dos veces el mismo refresh token es seguridad-crítico."""
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    refresh = reg.json()["refreshToken"]

    # Primer refresh: OK
    first = await client.post("/v1/auth/refresh", json={"refreshToken": refresh})
    assert first.status_code == 200

    # Segundo intento con el MISMO refresh: rechazado
    second = await client.post("/v1/auth/refresh", json={"refreshToken": refresh})
    assert second.status_code == 401
    assert second.json()["error"]["code"] == "auth.refresh_revoked"


@pytest.mark.asyncio
async def test_logout_revokes_refresh(client: AsyncClient) -> None:
    reg = await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    refresh = reg.json()["refreshToken"]

    logout = await client.post(
        "/v1/auth/logout", json={"refreshToken": refresh}
    )
    assert logout.status_code == 204

    # Intentar refrescar después de logout falla
    response = await client.post(
        "/v1/auth/refresh", json={"refreshToken": refresh}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.refresh_revoked"


@pytest.mark.asyncio
async def test_password_reset_request_is_silent(client: AsyncClient) -> None:
    """Password reset siempre responde 204 — no revela si el email existe."""
    # Email que no existe
    response_unknown = await client.post(
        "/v1/auth/password-reset", json={"email": "nobody@unknown-domain.com"}
    )
    assert response_unknown.status_code == 204

    # Email que sí existe
    await client.post("/v1/auth/register", json=REGISTER_PAYLOAD)
    response_known = await client.post(
        "/v1/auth/password-reset", json={"email": REGISTER_PAYLOAD["email"]}
    )
    assert response_known.status_code == 204


@pytest.mark.asyncio
async def test_validation_error_uses_canonical_shape(client: AsyncClient) -> None:
    """Pydantic validation se traduce a `{error: {code, message, requestId}}`."""
    response = await client.post(
        "/v1/auth/register",
        json={
            "email": "not-an-email",
            "password": "short",
            "organizationName": "x",
        },
    )
    assert response.status_code == 422
    body = response.json()
    assert "error" in body
    assert body["error"]["code"] == "validation.field_invalid"
    assert "details" in body["error"]
    assert body["error"]["requestId"].startswith("req_")
