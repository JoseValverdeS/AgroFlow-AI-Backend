"""Acceso a datos del módulo `identity`.

Capa fina sobre SQLAlchemy async. **Sin lógica de negocio** — solo
consultas y mutaciones. Cada método recibe una `AsyncSession` explícita
para que la unidad de trabajo viva en el servicio que la llama.

Patrón: clases sin estado con métodos async. La sesión se inyecta, no se
guarda en `self`.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.identity.models import Organization, Session, User


class IdentityRepository:
    """Repositorio plano sobre Organization / User / Session."""

    # ------------------------------------------------------- Organization

    async def get_organization_by_id(
        self, db: AsyncSession, org_id: uuid.UUID
    ) -> Organization | None:
        stmt = select(Organization).where(
            Organization.id == org_id,
            Organization.deleted_at.is_(None),
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def create_organization(
        self, db: AsyncSession, *, name: str
    ) -> Organization:
        org = Organization(name=name)
        db.add(org)
        await db.flush()
        return org

    # -------------------------------------------------------------- User

    async def get_user_by_id(
        self, db: AsyncSession, user_id: uuid.UUID
    ) -> User | None:
        stmt = select(User).where(User.id == user_id)
        return (await db.execute(stmt)).scalar_one_or_none()

    async def find_users_by_email(
        self, db: AsyncSession, *, email: str
    ) -> list[User]:
        """Busca usuarios por email (puede haber >1 si están en orgs distintas).

        El login resuelve la ambigüedad pidiendo `org_slug` cuando hay >1.
        Por ahora `organizations` no tiene `slug` — se filtra por
        `Organization.name` exacto.
        """
        stmt = select(User).where(User.email == email)
        return list((await db.execute(stmt)).scalars().all())

    async def get_user_by_email_and_org_name(
        self,
        db: AsyncSession,
        *,
        email: str,
        org_name: str,
    ) -> User | None:
        stmt = (
            select(User)
            .join(Organization, Organization.id == User.org_id)
            .where(User.email == email, Organization.name == org_name)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def email_exists_in_org(
        self, db: AsyncSession, *, org_id: uuid.UUID, email: str
    ) -> bool:
        stmt = select(User.id).where(
            User.org_id == org_id,
            User.email == email,
        )
        return (await db.execute(stmt)).scalar_one_or_none() is not None

    async def create_user(
        self,
        db: AsyncSession,
        *,
        org_id: uuid.UUID,
        email: str,
        password_hash: str,
        role: str,
        full_name: str | None = None,
        status: str = "active",
    ) -> User:
        user = User(
            org_id=org_id,
            email=email,
            password_hash=password_hash,
            role=role,
            full_name=full_name,
            status=status,
        )
        db.add(user)
        await db.flush()
        return user

    async def update_password_hash(
        self, db: AsyncSession, *, user_id: uuid.UUID, new_hash: str
    ) -> None:
        await db.execute(
            update(User).where(User.id == user_id).values(password_hash=new_hash)
        )

    async def touch_last_login(
        self, db: AsyncSession, *, user_id: uuid.UUID, when: datetime
    ) -> None:
        await db.execute(
            update(User).where(User.id == user_id).values(last_login_at=when)
        )

    # ----------------------------------------------------------- Session

    async def create_session(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        refresh_token_hash: str,
        issued_at: datetime,
        expires_at: datetime,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> Session:
        session = Session(
            user_id=user_id,
            refresh_token_hash=refresh_token_hash,
            issued_at=issued_at,
            expires_at=expires_at,
            user_agent=user_agent,
            ip=ip,
        )
        db.add(session)
        await db.flush()
        return session

    async def get_session_by_refresh_hash(
        self, db: AsyncSession, *, refresh_token_hash: str
    ) -> Session | None:
        stmt = select(Session).where(Session.refresh_token_hash == refresh_token_hash)
        return (await db.execute(stmt)).scalar_one_or_none()

    async def revoke_session(
        self, db: AsyncSession, *, session_id: uuid.UUID, when: datetime
    ) -> None:
        await db.execute(
            update(Session)
            .where(Session.id == session_id, Session.revoked_at.is_(None))
            .values(revoked_at=when)
        )


__all__ = ["IdentityRepository"]
