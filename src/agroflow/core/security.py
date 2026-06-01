"""Primitivas de seguridad: hashing de passwords y manejo de JWTs.

- **Passwords**: Argon2id vía `argon2-cffi`. Parámetros conservadores por
  defecto (alineados con OWASP); rehash automático si una password antigua
  fue hasheada con parámetros más débiles.
- **JWTs**: PyJWT con HS256 (suficiente para single-region). Tokens de
  acceso cortos (TTL en `settings.jwt_access_ttl_minutes`); refresh tokens
  largos (TTL en `settings.jwt_refresh_ttl_days`). El refresh **no se
  guarda en claro** en la DB: solo su `sha256` en `sessions.refresh_token_hash`.
- **Refresh rotation**: cada `/v1/auth/refresh` revoca el anterior y emite
  uno nuevo. Si un cliente intenta usar dos veces el mismo refresh, el
  segundo intento falla.

No exportamos nada de `argon2`/`jwt` fuera de este módulo — cualquier
cambio de algoritmo se concentra acá.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from agroflow.config import settings

# -----------------------------------------------------------------------------
# Argon2id — instancia única reutilizable
#
# Parámetros: defaults de argon2-cffi (time_cost=3, memory_cost=65536,
# parallelism=4, hash_len=32, salt_len=16). Son razonables para 2026 en un
# servidor moderno; un hash tarda ~50-100ms.
# -----------------------------------------------------------------------------
_password_hasher: Final = PasswordHasher()


def hash_password(plain: str) -> str:
    """Devuelve el hash Argon2id de una password.

    El hash contiene salt + parámetros embebidos (formato PHC), así que
    persistirlo como `varchar(255)` basta.
    """
    if not plain:
        raise ValueError("password must be non-empty")
    return _password_hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Verifica una password contra su hash.

    Devuelve `True` si coincide. **No revela detalles** en falsos (mismatch,
    formato inválido, etc.) — sólo `True` o `False`.
    """
    try:
        _password_hasher.verify(hashed, plain)
        return True
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(hashed: str) -> bool:
    """Indica si una password debería re-hashearse (parámetros antiguos)."""
    try:
        return _password_hasher.check_needs_rehash(hashed)
    except InvalidHashError:
        return True


# -----------------------------------------------------------------------------
# JWT — access tokens
#
# Payload mínimo:
#   sub  : user_id (UUID string)
#   org  : org_id (UUID string)
#   role : "owner"|"admin"|"agronomist"|"operator"|"viewer"
#   iat  : issued at (epoch seconds)
#   exp  : expires at (epoch seconds)
#   jti  : jwt id (UUID4 string) — útil para revocación futura
#   typ  : "access"
#
# Refresh tokens NO van como JWT: son opacos (32 bytes aleatorios), su sha256
# se guarda en `sessions`. Esto evita problemas de revocación.
# -----------------------------------------------------------------------------


@dataclass(slots=True, frozen=True)
class AccessTokenPayload:
    """Decodificación tipada del access token."""

    user_id: uuid.UUID
    org_id: uuid.UUID
    role: str
    issued_at: datetime
    expires_at: datetime
    jti: str


class TokenError(Exception):
    """Error al decodificar/verificar un JWT."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def create_access_token(
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    role: str,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Genera un access token JWT. Devuelve `(token, expires_at)`."""
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=settings.jwt_access_ttl_minutes)
    jti = str(uuid.uuid4())

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": jti,
        "typ": "access",
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, expires_at


def decode_access_token(token: str) -> AccessTokenPayload:
    """Decodifica y valida un access token. Lanza `TokenError` si falla."""
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub", "org", "role", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("auth.token_expired", "Access token expirado.") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError("auth.invalid_token", "Access token inválido.") from exc

    if raw.get("typ") != "access":
        raise TokenError("auth.invalid_token", "Tipo de token incorrecto.")

    try:
        return AccessTokenPayload(
            user_id=uuid.UUID(str(raw["sub"])),
            org_id=uuid.UUID(str(raw["org"])),
            role=str(raw["role"]),
            issued_at=datetime.fromtimestamp(int(raw["iat"]), tz=UTC),
            expires_at=datetime.fromtimestamp(int(raw["exp"]), tz=UTC),
            jti=str(raw.get("jti", "")),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise TokenError("auth.invalid_token", "Estructura de token incorrecta.") from exc


# -----------------------------------------------------------------------------
# Refresh tokens — opacos, hash-only en DB
# -----------------------------------------------------------------------------

REFRESH_TOKEN_BYTES: Final[int] = 32  # 256 bits


def generate_refresh_token() -> str:
    """Devuelve un refresh token opaco (URL-safe, 43 chars base64)."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(token: str) -> str:
    """sha256 en hex. Lo que persistimos en `sessions.refresh_token_hash`.

    Usamos sha256 (no bcrypt/argon2) porque el token ya tiene 256 bits de
    entropía pura — no necesita un KDF lento; necesita lookup constante.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def refresh_token_expires_at(now: datetime | None = None) -> datetime:
    """Fecha de expiración de un refresh recién emitido."""
    base = now or datetime.now(UTC)
    return base + timedelta(days=settings.jwt_refresh_ttl_days)


__all__ = [
    "AccessTokenPayload",
    "TokenError",
    "create_access_token",
    "decode_access_token",
    "generate_refresh_token",
    "hash_password",
    "hash_refresh_token",
    "needs_rehash",
    "refresh_token_expires_at",
    "verify_password",
]
