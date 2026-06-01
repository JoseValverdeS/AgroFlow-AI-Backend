"""Pydantic v2 schemas del módulo `identity`.

Convenciones:
- Input shapes terminan en `In`, response en `Out`.
- Los nombres de campos respetan `camelCase` cuando el frontend ya los
  espera así (`fullName`, `farmIds`, `accessToken`, `refreshToken`,
  `createdAt`) usando `alias` + `populate_by_name=True`.
- Todos los TTL los hidrata el servicio desde `settings`, no hay valores
  por defecto en estos schemas.

Alineado con `docs/frontend-alignment.md §10.1` y `frontend-context.md
§7`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# Mismo set que `identity.models.USER_ROLES` + agronomist
UserRole = Literal["owner", "admin", "agronomist", "operator", "viewer"]
UserStatus = Literal["active", "invited", "suspended", "disabled"]


class _CamelModel(BaseModel):
    """Base que serializa con alias camelCase pero acepta snake_case en entrada."""

    model_config = ConfigDict(
        populate_by_name=True,
        from_attributes=True,
        str_strip_whitespace=True,
    )


# ---------------------------------------------------------------------- inputs


class LoginIn(BaseModel):
    """Cuerpo de `POST /v1/auth/login`."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    # Si el email existe en más de una org, el cliente debe pasar `org_slug`
    # en el segundo intento. Opcional en el primero.
    org_slug: str | None = Field(default=None, max_length=120)


class RefreshIn(BaseModel):
    """Cuerpo de `POST /v1/auth/refresh`."""

    refresh_token: str = Field(min_length=10, max_length=500, alias="refreshToken")

    model_config = ConfigDict(populate_by_name=True)


class LogoutIn(BaseModel):
    """Cuerpo de `POST /v1/auth/logout`."""

    refresh_token: str | None = Field(
        default=None, max_length=500, alias="refreshToken"
    )

    model_config = ConfigDict(populate_by_name=True)


class RegisterIn(BaseModel):
    """Cuerpo de `POST /v1/auth/register`.

    El registro crea **una organización nueva** + el usuario `owner` de
    esa org. Para invitar usuarios a una org existente, usar otro
    endpoint (Fase 2).
    """

    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    full_name: str | None = Field(
        default=None, min_length=1, max_length=200, alias="fullName"
    )
    organization_name: str = Field(
        min_length=1, max_length=200, alias="organizationName"
    )

    model_config = ConfigDict(populate_by_name=True)


class PasswordResetRequestIn(BaseModel):
    """Cuerpo de `POST /v1/auth/password-reset`."""

    email: EmailStr


class MePatchIn(BaseModel):
    """Cuerpo de `PATCH /v1/me` — actualizar perfil propio.

    Solo permite cambiar metadatos suaves del perfil. NO se permite
    cambiar email, password, role ni status — esos van por endpoints
    dedicados.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    full_name: str | None = Field(
        default=None, min_length=1, max_length=200, alias="fullName"
    )


# --------------------------------------------------------------------- outputs


class UserOut(_CamelModel):
    """Representación pública de un User (la que recibe el frontend)."""

    id: uuid.UUID
    email: EmailStr
    full_name: str | None = Field(default=None, serialization_alias="fullName")
    role: UserRole
    org_id: uuid.UUID = Field(serialization_alias="orgId")
    # Lista de finca-IDs que el usuario puede ver. Para MVP: todas las
    # farms de su org. Multi-finca granular se introduce en Fase 5.
    farm_ids: list[uuid.UUID] = Field(default_factory=list, serialization_alias="farmIds")
    created_at: datetime = Field(serialization_alias="createdAt")


class TokenPair(_CamelModel):
    """Par de tokens devuelto en login / refresh."""

    access_token: str = Field(serialization_alias="accessToken")
    refresh_token: str = Field(serialization_alias="refreshToken")
    token_type: Literal["bearer"] = Field(default="bearer", serialization_alias="tokenType")
    expires_at: datetime = Field(serialization_alias="expiresAt")


class LoginOut(_CamelModel):
    """Respuesta de `POST /v1/auth/login` y `POST /v1/auth/register`."""

    access_token: str = Field(serialization_alias="accessToken")
    refresh_token: str = Field(serialization_alias="refreshToken")
    expires_at: datetime = Field(serialization_alias="expiresAt")
    user: UserOut


__all__ = [
    "LoginIn",
    "LoginOut",
    "LogoutIn",
    "MePatchIn",
    "PasswordResetRequestIn",
    "RefreshIn",
    "RegisterIn",
    "TokenPair",
    "UserOut",
    "UserRole",
    "UserStatus",
]
