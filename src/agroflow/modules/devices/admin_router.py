"""Endpoints admin de devices.

Hoy solo expone el renderizado del archivo `passwords` de Mosquitto
para que el operador (o un cron) lo copie al broker. NO se sincroniza
automaticamente: el contrato con Mosquitto sigue siendo el archivo
`/mosquitto/config/passwords` que se carga al reload.

Workflow tipico:
    GET /v1/admin/mqtt-passwords-file  -> body text/plain con N lineas
    scp / fly ssh sftp ... /mosquitto/config/passwords
    fly ssh console -a agroflow-mqtt -C "kill -HUP 1"

A futuro, sustituir por mosquitto-go-auth contra esta misma DB y este
endpoint queda obsoleto.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from agroflow.api.deps import CurrentUser, DbDep
from agroflow.api.errors import ApiError, ErrorCode
from agroflow.modules.devices.models import Device
from agroflow.modules.devices.mqtt_password import mosquitto_password_line
from agroflow.modules.identity.models import User

router = APIRouter(prefix="/v1/admin", tags=["admin"])


_ADMIN_READ_ROLES = {"owner", "admin"}


def _ensure_admin(user: User) -> None:
    if user.role not in _ADMIN_READ_ROLES:
        raise ApiError(
            status_code=403,
            code=ErrorCode.PERMISSION_DENIED,
            message="Solo owner/admin pueden leer las credenciales agregadas.",
        )


@router.get(
    "/mqtt-passwords-file",
    response_class=PlainTextResponse,
    summary="Renderiza el archivo `passwords` de Mosquitto para la organizacion",
    description=(
        "Devuelve `text/plain` con una linea por device en formato "
        "`username:$7$iters$salt$hash` (compatible con Mosquitto 2.x). "
        "El operador es responsable de subir el archivo al broker y "
        "ejecutar SIGHUP para que recargue. "
        "Solo incluye devices con `mqtt_password_hash` no NULL — los "
        "anteriores a la migracion 0010 deben rotar primero."
    ),
    responses={
        200: {
            "description": "Archivo passwords renderizado.",
            "content": {
                "text/plain": {
                    "example": (
                        "dev_a1b2c3d4e5f6:$7$101$<salt>$<hash>\n"
                        "dev_aabbccddeeff:$7$101$<salt>$<hash>\n"
                    )
                }
            },
        },
        403: {"description": "Rol no autorizado (no owner/admin)."},
    },
)
async def get_mqtt_passwords_file(
    user: CurrentUser, db: DbDep
) -> PlainTextResponse:
    _ensure_admin(user)

    stmt = (
        select(Device.mqtt_username, Device.mqtt_password_hash)
        .where(
            Device.org_id == user.org_id,
            Device.mqtt_password_hash.is_not(None),
        )
        .order_by(Device.mqtt_username.asc())
    )
    rows: list[tuple[str, str]] = list(
        (await db.execute(stmt)).all()  # type: ignore[arg-type]
    )

    lines = [
        mosquitto_password_line(username, hash_str)
        for username, hash_str in rows
        if hash_str
    ]
    body = ("\n".join(lines) + "\n") if lines else ""
    return PlainTextResponse(
        content=body,
        media_type="text/plain; charset=utf-8",
        headers={"X-Device-Count": str(len(lines))},
    )


__all__ = ["router"]
