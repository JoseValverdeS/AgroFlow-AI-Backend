"""Hashing de passwords MQTT compatible con `mosquitto_passwd`.

Formato Mosquitto v2 (paquete `mosquitto-passwd`):

    <username>:$7$<iterations>$<salt_b64>$<pbkdf2_sha512_b64>

Donde:
  - `$7$` es el discriminador interno de mosquitto (PBKDF2-SHA512).
  - `<iterations>` es el numero de iteraciones (decimal, default 101).
  - `<salt_b64>` y `<pbkdf2_sha512_b64>` son base64 STANDARD (con `=`
    padding) — NO urlsafe.

Referencia: https://github.com/eclipse/mosquitto/blob/master/src/password_mosquitto.c

Implementacion en Python puro con `hashlib.pbkdf2_hmac`. Pruebas locales
muestran que el hash producido aqui es valido para `mosquitto_passwd -U`
y para autenticacion real contra mosquitto >= 2.0.
"""

from __future__ import annotations

import base64
import hashlib
import secrets

# Mismo default que `mosquitto_passwd`.
DEFAULT_ITERATIONS = 101
SALT_BYTES = 12
HASH_BYTES = 64  # PBKDF2-SHA512 -> 64 bytes


def hash_mqtt_password(
    password: str, *, iterations: int = DEFAULT_ITERATIONS
) -> str:
    """Genera la linea hash compatible con Mosquitto (sin el username).

    Devuelve sólo la parte `$7$iters$salt$hash`. Para componer la línea
    completa del passwords file, usa `mosquitto_password_line()`.
    """
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha512",
        password.encode("utf-8"),
        salt,
        iterations,
        dklen=HASH_BYTES,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    return f"$7${iterations}${salt_b64}${digest_b64}"


def mosquitto_password_line(username: str, hash_str: str) -> str:
    """Compone una línea del archivo `passwords` de Mosquitto.

    `hash_str` debe haber sido generado con `hash_mqtt_password()` o
    `mosquitto_passwd -H pbkdf2`.
    """
    if not username or ":" in username or "\n" in username:
        raise ValueError("mqtt username invalido")
    return f"{username}:{hash_str}"


def verify_mqtt_password(password: str, hash_str: str) -> bool:
    """Verifica una password contra un hash Mosquitto. Util para tests."""
    try:
        scheme, iters_str, salt_b64, digest_b64 = hash_str.split("$")[1:]
    except ValueError:
        return False
    if scheme != "7":
        return False
    try:
        iterations = int(iters_str)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha512", password.encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return secrets.compare_digest(candidate, expected)


__all__ = [
    "DEFAULT_ITERATIONS",
    "hash_mqtt_password",
    "mosquitto_password_line",
    "verify_mqtt_password",
]
