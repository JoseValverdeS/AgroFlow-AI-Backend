"""Routers FastAPI del módulo `identity`.

Rutas expuestas:
    POST /v1/auth/login
    POST /v1/auth/refresh
    POST /v1/auth/logout
    POST /v1/auth/register
    POST /v1/auth/password-reset
    GET  /v1/me

Convención: cada ruta consume `DbDep` y delega en `IdentityService`. La
inyección del servicio se hace vía `Depends` para que los tests puedan
sobrescribirlo.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.api.rate_limit import rate_limit
from agroflow.modules.identity.schemas import (
    LoginIn,
    LoginOut,
    LogoutIn,
    MePatchIn,
    PasswordResetRequestIn,
    RefreshIn,
    RegisterIn,
    TokenPair,
    UserOut,
)
from agroflow.modules.identity.service import IdentityService


def get_identity_service() -> IdentityService:
    """Dependency factory: instancia un servicio por request.

    Los tests sobreescriben este símbolo con `app.dependency_overrides`.
    """
    return IdentityService()


ServiceDep = Annotated[IdentityService, Depends(get_identity_service)]


# ----------------------------------------------------------------------- AUTH


auth_router = APIRouter(prefix="/v1/auth", tags=["auth"])


def _client_meta(request: Request, user_agent: str | None) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    return user_agent, ip


@auth_router.post(
    "/login",
    response_model=LoginOut,
    dependencies=[Depends(rate_limit("auth_login", limit=10, window_s=60))],
)
async def login(
    payload: LoginIn,
    request: Request,
    db: DbDep,
    service: ServiceDep,
    user_agent: Annotated[str | None, Header(alias="user-agent")] = None,
) -> LoginOut:
    """Login con email + password. Devuelve par de tokens + usuario."""
    ua, ip = _client_meta(request, user_agent)
    return await service.login(
        db,
        email=payload.email,
        password=payload.password,
        org_slug=payload.org_slug,
        user_agent=ua,
        ip=ip,
    )


@auth_router.post(
    "/refresh",
    response_model=TokenPair,
    dependencies=[Depends(rate_limit("auth_refresh", limit=30, window_s=60))],
)
async def refresh(
    payload: RefreshIn,
    request: Request,
    db: DbDep,
    service: ServiceDep,
    user_agent: Annotated[str | None, Header(alias="user-agent")] = None,
) -> TokenPair:
    """Intercambia un refresh válido por un par nuevo. Rota el refresh."""
    ua, ip = _client_meta(request, user_agent)
    return await service.refresh(
        db, refresh_token=payload.refresh_token, user_agent=ua, ip=ip
    )


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    payload: LogoutIn,
    db: DbDep,
    service: ServiceDep,
) -> None:
    """Revoca el refresh token. Idempotente."""
    await service.logout(db, refresh_token=payload.refresh_token)


@auth_router.post(
    "/register",
    response_model=LoginOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", limit=5, window_s=60))],
)
async def register(
    payload: RegisterIn,
    request: Request,
    db: DbDep,
    service: ServiceDep,
    user_agent: Annotated[str | None, Header(alias="user-agent")] = None,
) -> LoginOut:
    """Crea una nueva organización + un usuario `owner` + emite tokens."""
    ua, ip = _client_meta(request, user_agent)
    return await service.register(
        db,
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
        organization_name=payload.organization_name,
        user_agent=ua,
        ip=ip,
    )


@auth_router.post("/password-reset", status_code=status.HTTP_204_NO_CONTENT)
async def password_reset_request(
    payload: PasswordResetRequestIn,
    db: DbDep,
    service: ServiceDep,
) -> None:
    """Inicia un reset de password. NUNCA revela si el email existe."""
    await service.request_password_reset(db, email=payload.email)


# ------------------------------------------------------------------------- ME


me_router = APIRouter(tags=["me"])


@me_router.get("/v1/me", response_model=UserOut)
async def get_me(
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> UserOut:
    """Devuelve el `User` del JWT (incluye `farmIds` de la org)."""
    return await service.get_me(db, user=user)


@me_router.patch("/v1/me", response_model=UserOut)
async def patch_me(
    payload: MePatchIn,
    user: CurrentUser,
    db: DbDep,
    service: ServiceDep,
) -> UserOut:
    """Actualiza metadatos del perfil propio (full_name)."""
    return await service.patch_me(db, user=user, payload=payload)


__all__ = ["auth_router", "get_identity_service", "me_router"]
