"""Modelos ORM del módulo `identity`.

Tablas:
    - organizations  : tenant raíz; lleva soft-delete.
    - users          : usuarios pertenecientes a una organización.
    - sessions       : refresh tokens activos (bcrypt-hashed).

Multi-tenant: cada `User` pertenece a una `Organization`. El backend siempre
filtra por `org_id` resuelto del JWT — nunca se confía en uno provisto por el
cliente.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agroflow.core.db import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    uuid_fk,
    uuid_pk,
)

if TYPE_CHECKING:
    from agroflow.modules.devices.models import Device
    from agroflow.modules.farms.models import Farm

# -----------------------------------------------------------------------------
# Roles soportados
#
# Se almacenan como `varchar` con CHECK constraint en lugar de enum nativo
# para poder añadir/cambiar roles sin migración pesada.
# -----------------------------------------------------------------------------
USER_ROLES: tuple[str, ...] = ("owner", "admin", "agronomist", "operator", "viewer")
USER_STATUSES: tuple[str, ...] = ("active", "invited", "suspended", "disabled")


class Organization(Base, TimestampMixin, SoftDeleteMixin):
    """Tenant raíz del sistema. Cada usuario y dato pertenece a una org."""

    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="UTC",
        server_default="UTC",
    )

    # Relaciones (lazy="raise" para forzar joins explícitos en repos)
    users: Mapped[list[User]] = relationship(
        "User", back_populates="organization", lazy="raise"
    )
    farms: Mapped[list[Farm]] = relationship(
        "Farm", back_populates="organization", lazy="raise"
    )
    devices: Mapped[list[Device]] = relationship(
        "Device", back_populates="organization", lazy="raise"
    )

    __table_args__ = (
        UniqueConstraint("name", name="uq_organizations_name"),
    )


class User(Base, TimestampMixin):
    """Usuario humano. Pertenece a una sola organización."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="viewer",
        server_default="viewer",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        server_default="active",
    )

    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    organization: Mapped[Organization] = relationship(
        "Organization", back_populates="users", lazy="raise"
    )
    sessions: Mapped[list[Session]] = relationship(
        "Session",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        # Email único dentro de la organización (multi-tenant friendly).
        UniqueConstraint("org_id", "email", name="uq_users_org_id_email"),
        CheckConstraint(
            "role IN ('owner', 'admin', 'agronomist', 'operator', 'viewer')",
            name="role_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'invited', 'suspended', 'disabled')",
            name="status_valid",
        ),
        Index("ix_users_email_lower", "email"),
    )


class Session(Base):
    """Refresh token activo de un usuario.

    El token en sí no se almacena en claro: guardamos sólo su hash (sha256
    truncado o bcrypt) y comparamos al refrescar.
    """

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = uuid_fk(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ip: Mapped[str | None] = mapped_column(INET, nullable=True)

    user: Mapped[User] = relationship(
        "User", back_populates="sessions", lazy="raise"
    )

    __table_args__ = (
        Index("ix_sessions_user_expires", "user_id", "expires_at"),
    )
