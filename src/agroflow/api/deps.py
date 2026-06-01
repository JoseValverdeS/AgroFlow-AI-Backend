"""Dependencias compartidas de FastAPI.

- `get_db`: yields `AsyncSession` y la cierra (delegado al `get_session`
  del core).
- `get_current_user`: lee el header `Authorization: Bearer <jwt>`,
  decodifica, carga el `User` y verifica que esté `active`. **Único punto
  de entrada de identidad** del backend.
- `require_role`: factory de dependencias para restringir endpoints por
  rol (`Depends(require_role("admin", "owner"))`).

Diseño:
- No usamos `OAuth2PasswordBearer` con `tokenUrl` porque ese helper
  fuerza un flujo concreto y añade ruido al OpenAPI. Leemos el header a
  mano.
- Las dependencias devuelven instancias del **modelo SQLAlchemy** (no
  Pydantic). Cada router decide si exponer un schema diferente al
  cliente.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Final

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.db import get_session
from agroflow.core.request_context import update_user_in_context
from agroflow.core.security import TokenError, decode_access_token
from agroflow.modules.identity.models import User

_BEARER_PREFIX: Final[str] = "Bearer "


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: cede una `AsyncSession`."""
    async for session in get_session():
        yield session


DbDep = Annotated[AsyncSession, Depends(get_db)]


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        raise ApiError(
            status_code=401,
            code=ErrorCode.AUTH_NOT_AUTHENTICATED,
            message="Authorization header faltante.",
        )
    if not authorization.startswith(_BEARER_PREFIX):
        raise ApiError(
            status_code=401,
            code=ErrorCode.AUTH_INVALID_TOKEN,
            message="Authorization header malformado (se esperaba Bearer).",
        )
    return authorization[len(_BEARER_PREFIX) :].strip()


async def get_current_user(
    db: DbDep,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    """Resuelve el `User` autenticado a partir del JWT.

    Lanza `ApiError(401)` si:
    - falta header,
    - el token es inválido o está expirado,
    - el `User` no existe,
    - el `User` está `disabled` / `suspended`.
    """
    token = _extract_bearer(authorization)
    try:
        payload = decode_access_token(token)
    except TokenError as exc:
        raise ApiError(
            status_code=401,
            code=exc.code,
            message=exc.message,
        ) from exc

    stmt = select(User).where(User.id == payload.user_id)
    user = (await db.execute(stmt)).scalar_one_or_none()

    if user is None:
        raise ApiError(
            status_code=401,
            code=ErrorCode.AUTH_INVALID_TOKEN,
            message="El usuario del token ya no existe.",
        )

    if user.status != "active":
        raise ApiError(
            status_code=401,
            code=ErrorCode.AUTH_USER_DISABLED,
            message="Usuario inactivo o suspendido.",
        )

    if user.org_id != payload.org_id:
        # El usuario fue movido a otra org (caso raro) → forzar relogin.
        raise ApiError(
            status_code=401,
            code=ErrorCode.AUTH_INVALID_TOKEN,
            message="El token no coincide con la organización del usuario.",
        )

    # Enriquecer el request context con el user para que el audit lo lea
    update_user_in_context(user_id=user.id, org_id=user.org_id)

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*allowed_roles: str):
    """Factory: devuelve una dependencia que sólo deja pasar `allowed_roles`.

    Ejemplo:

        @router.post(
            "/v1/devices/register",
            dependencies=[Depends(require_role("owner", "admin"))],
        )
        async def register_device(...): ...
    """
    allowed = set(allowed_roles)

    async def _checker(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no tiene permiso para esta acción.",
            )
        return user

    return _checker


def ensure_same_org(user: User, org_id: uuid.UUID) -> None:
    """Hard-stop si un usuario intenta acceder a recursos de otra org."""
    if user.org_id != org_id:
        raise ApiError(
            status_code=403,
            code=ErrorCode.TENANT_CROSS_ORG_ACCESS,
            message="No tenés acceso a recursos de otra organización.",
        )


__all__ = [
    "CurrentUser",
    "DbDep",
    "ensure_same_org",
    "get_current_user",
    "get_db",
    "require_role",
]
