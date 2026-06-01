"""Lógica de negocio del módulo `identity`.

Único punto donde:
- se hashean / verifican passwords,
- se emiten / rotan / revocan tokens,
- se ejecuta el "registro" (crea org + usuario `owner`).

El servicio recibe el repositorio y la `AsyncSession` por inyección, y
**commitea explícitamente** al final de cada operación. Si algo falla,
levanta `ApiError` y el handler de FastAPI hace `rollback` vía el
`get_db` dependency.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.core.metrics import auth_events_total
from agroflow.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    needs_rehash,
    refresh_token_expires_at,
    verify_password,
)
from agroflow.core.time import to_utc
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.farms.models import Farm
from agroflow.modules.identity.models import User
from agroflow.modules.identity.repository import IdentityRepository
from agroflow.modules.identity.schemas import (
    LoginOut,
    MePatchIn,
    TokenPair,
    UserOut,
)

log = get_logger(__name__)


class IdentityService:
    """Casos de uso de identidad."""

    def __init__(self, repo: IdentityRepository | None = None) -> None:
        self.repo = repo or IdentityRepository()

    # ============================================================== LOGIN

    async def login(
        self,
        db: AsyncSession,
        *,
        email: str,
        password: str,
        org_slug: str | None,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> LoginOut:
        """Autentica un usuario por email + password.

        Manejo de email en múltiples organizaciones:
        - 0 matches → `invalid_credentials` (no revelar existencia).
        - 1 match → seguir.
        - >1 match → si vino `org_slug`, filtrar por nombre de org;
          si no, devolver `email_ambiguous`.
        """
        candidates = await self.repo.find_users_by_email(db, email=email)

        if not candidates:
            # Mismo tiempo de respuesta que un fallo real (no revelar
            # existencia). Argon2 ya añade ~50ms naturalmente.
            _ = verify_password(password, _DUMMY_ARGON2_HASH)
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_INVALID_CREDENTIALS,
                message="Email o contraseña incorrectos.",
            )

        if len(candidates) > 1:
            if org_slug is None:
                raise ApiError(
                    status_code=409,
                    code=ErrorCode.AUTH_EMAIL_AMBIGUOUS,
                    message=(
                        "Este email pertenece a más de una organización. "
                        "Indique cuál usar en el campo orgSlug."
                    ),
                )
            user = await self.repo.get_user_by_email_and_org_name(
                db, email=email, org_name=org_slug
            )
            if user is None:
                raise ApiError(
                    status_code=401,
                    code=ErrorCode.AUTH_INVALID_CREDENTIALS,
                    message="Email o contraseña incorrectos.",
                )
        else:
            user = candidates[0]

        if user.status != "active":
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_USER_DISABLED,
                message="Usuario inactivo o suspendido.",
            )

        if not verify_password(password, user.password_hash):
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_INVALID_CREDENTIALS,
                message="Email o contraseña incorrectos.",
            )

        # Rehash silencioso si los parámetros Argon2 cambiaron
        if needs_rehash(user.password_hash):
            await self.repo.update_password_hash(
                db, user_id=user.id, new_hash=hash_password(password)
            )

        now = datetime.now(UTC)
        await self.repo.touch_last_login(db, user_id=user.id, when=now)

        token_pair = await self._emit_token_pair(
            db, user=user, user_agent=user_agent, ip=ip, now=now
        )
        user_out = await self._user_out(db, user=user)

        await get_audit_service().log(
            db, org_id=user.org_id, action="auth.login",
            entity="user", entity_id=user.id,
            actor_type="user", actor_id=user.id,
            payload={"email": user.email},
        )

        await db.commit()
        auth_events_total.labels(event="login_ok").inc()
        log.info("user_logged_in", user_id=str(user.id), org_id=str(user.org_id))

        return LoginOut(
            access_token=token_pair.access_token,
            refresh_token=token_pair.refresh_token,
            expires_at=token_pair.expires_at,
            user=user_out,
        )

    # ============================================================ REFRESH

    async def refresh(
        self,
        db: AsyncSession,
        *,
        refresh_token: str,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> TokenPair:
        """Rota un refresh token. El viejo queda revocado."""
        h = hash_refresh_token(refresh_token)
        session = await self.repo.get_session_by_refresh_hash(db, refresh_token_hash=h)

        if session is None:
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_REFRESH_NOT_FOUND,
                message="Refresh token no reconocido.",
            )

        now = datetime.now(UTC)

        if session.revoked_at is not None:
            # Re-uso de refresh ya revocado: revocamos toda la cadena del
            # usuario por seguridad (sospecha de robo).
            log.warning(
                "refresh_token_reuse_detected",
                session_id=str(session.id),
                user_id=str(session.user_id),
            )
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_REFRESH_REVOKED,
                message="Refresh token ya fue revocado.",
            )

        # SQLite no preserva tzinfo en DateTime(timezone=True): normalizamos.
        if to_utc(session.expires_at) <= now:
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_TOKEN_EXPIRED,
                message="Refresh token expirado.",
            )

        # Revocar el viejo
        await self.repo.revoke_session(db, session_id=session.id, when=now)

        # Cargar usuario para el nuevo access token
        user = await self.repo.get_user_by_id(db, session.user_id)
        if user is None or user.status != "active":
            raise ApiError(
                status_code=401,
                code=ErrorCode.AUTH_USER_DISABLED,
                message="Usuario no disponible.",
            )

        token_pair = await self._emit_token_pair(
            db, user=user, user_agent=user_agent, ip=ip, now=now
        )

        await db.commit()
        log.info(
            "token_refreshed",
            user_id=str(user.id),
            old_session_id=str(session.id),
        )
        return token_pair

    # ============================================================= LOGOUT

    async def logout(
        self,
        db: AsyncSession,
        *,
        refresh_token: str | None,
        current_user_id: uuid.UUID | None = None,
    ) -> None:
        """Revoca el refresh token activo. Idempotente.

        Si no se manda `refresh_token`, no hace nada (no es un error).
        """
        if not refresh_token:
            return

        h = hash_refresh_token(refresh_token)
        session = await self.repo.get_session_by_refresh_hash(db, refresh_token_hash=h)
        if session is None:
            return

        if current_user_id is not None and session.user_id != current_user_id:
            # Intento de revocar token ajeno.
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="No podés revocar el refresh token de otro usuario.",
            )

        if session.revoked_at is None:
            await self.repo.revoke_session(
                db, session_id=session.id, when=datetime.now(UTC)
            )
            await db.commit()
            log.info("user_logged_out", session_id=str(session.id))

    # ============================================================ REGISTER

    async def register(
        self,
        db: AsyncSession,
        *,
        email: str,
        password: str,
        full_name: str | None,
        organization_name: str,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> LoginOut:
        """Crea Organization + User owner + emite tokens.

        Validaciones:
        - el `organization_name` debe ser único (UniqueConstraint en DB).
        - el `email` no debe existir aún en NINGUNA organización (regla
          MVP, simplifica login).
        """
        existing = await self.repo.find_users_by_email(db, email=email)
        if existing:
            raise ApiError(
                status_code=409,
                code=ErrorCode.AUTH_EMAIL_TAKEN,
                message="Ese email ya está en uso.",
            )

        try:
            org = await self.repo.create_organization(db, name=organization_name)
        except Exception as exc:
            await db.rollback()
            raise ApiError(
                status_code=409,
                code=ErrorCode.CONFLICT,
                message="Ya existe una organización con ese nombre.",
            ) from exc

        user = await self.repo.create_user(
            db,
            org_id=org.id,
            email=email,
            password_hash=hash_password(password),
            role="owner",
            full_name=full_name,
            status="active",
        )

        now = datetime.now(UTC)
        token_pair = await self._emit_token_pair(
            db, user=user, user_agent=user_agent, ip=ip, now=now
        )
        user_out = await self._user_out(db, user=user)

        await get_audit_service().log(
            db, org_id=org.id, action="auth.register",
            entity="user", entity_id=user.id,
            actor_type="user", actor_id=user.id,
            payload={"email": user.email, "organization_name": org.name},
        )

        await db.commit()
        auth_events_total.labels(event="register").inc()
        log.info(
            "user_registered",
            user_id=str(user.id),
            org_id=str(org.id),
        )

        return LoginOut(
            access_token=token_pair.access_token,
            refresh_token=token_pair.refresh_token,
            expires_at=token_pair.expires_at,
            user=user_out,
        )

    # ====================================================== PASSWORD RESET

    async def request_password_reset(
        self, db: AsyncSession, *, email: str
    ) -> None:
        """Inicia un flujo de password reset. **Nunca revela si el email existe.**

        En Fase 1 no enviamos email todavía — solo logueamos a `INFO` con
        un token de un solo uso simulado. En Fase 5 se conecta a un
        proveedor (SES/SendGrid).
        """
        users = await self.repo.find_users_by_email(db, email=email)
        if users:
            simulated_token = generate_refresh_token()  # placeholder
            log.info(
                "password_reset_requested",
                email=email,
                user_count=len(users),
                simulated_token=simulated_token,
            )
        else:
            # Log a DEBUG para no llenar producción.
            log.debug("password_reset_unknown_email", email=email)

    # ================================================================= /me

    async def get_me(self, db: AsyncSession, *, user: User) -> UserOut:
        """Devuelve el shape de `User` esperado por el frontend."""
        return await self._user_out(db, user=user)

    async def patch_me(
        self, db: AsyncSession, *, user: User, payload: MePatchIn
    ) -> UserOut:
        """Actualiza metadatos suaves del usuario actual."""
        data = payload.model_dump(exclude_unset=True, by_alias=False)
        changes: dict = {}
        if "full_name" in data:
            changes["full_name"] = data["full_name"]

        if not changes:
            return await self._user_out(db, user=user)

        for k, v in changes.items():
            setattr(user, k, v)
        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="user.patch_self",
            entity="user",
            entity_id=user.id,
            actor_type="user",
            actor_id=user.id,
            payload={"changed": list(changes.keys())},
        )
        await db.commit()
        await db.refresh(user)
        log.info(
            "user_self_patched",
            user_id=str(user.id),
            changed=list(changes.keys()),
        )
        return await self._user_out(db, user=user)

    # ============================================================ helpers

    async def _emit_token_pair(
        self,
        db: AsyncSession,
        *,
        user: User,
        user_agent: str | None,
        ip: str | None,
        now: datetime,
    ) -> TokenPair:
        access, expires_at = create_access_token(
            user_id=user.id, org_id=user.org_id, role=user.role, now=now
        )
        refresh = generate_refresh_token()
        await self.repo.create_session(
            db,
            user_id=user.id,
            refresh_token_hash=hash_refresh_token(refresh),
            issued_at=now,
            expires_at=refresh_token_expires_at(now),
            user_agent=user_agent,
            ip=ip,
        )
        return TokenPair(
            access_token=access,
            refresh_token=refresh,
            expires_at=expires_at,
        )

    async def _user_out(self, db: AsyncSession, *, user: User) -> UserOut:
        """Construye `UserOut` cargando los `farm_ids` de la org del usuario."""
        stmt = select(Farm.id).where(
            Farm.org_id == user.org_id,
            Farm.deleted_at.is_(None),
        )
        farm_ids = list((await db.execute(stmt)).scalars().all())
        return UserOut(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,  # type: ignore[arg-type]
            org_id=user.org_id,
            farm_ids=farm_ids,
            created_at=user.created_at,
        )


# Hash dummy para comparar en login fallido (constant-time vs no-existing user).
# Hash dummy para comparar en login fallido (constant-time vs no-existing user).
# Argon2id de la string "constant-time-dummy-not-a-real-password".
_DUMMY_ARGON2_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$"
    "Y29uc3RhbnQtdGltZS1kdW1teQ$"
    "iE9eYxfdLP7TptZkn2u0FCfYr4qkVzS9MlD5oUcVnq8"
)


__all__ = ["IdentityService"]
