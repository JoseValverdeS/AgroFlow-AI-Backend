"""Sistema canónico de errores HTTP.

El cuerpo de error de TODAS las respuestas 4xx/5xx sigue el shape:

```json
{
  "error": {
    "code": "auth.invalid_credentials",
    "message": "Email o contraseña incorrectos.",
    "requestId": "req_01H...",
    "details": { ... }   // opcional
  }
}
```

Este shape está alineado con `docs/frontend-alignment.md §10.11` y con
`ApiError` del frontend (`src/types/api.ts`).

### Códigos canónicos

Por convención cada `code` es `<dominio>.<motivo>` en snake_case. Los
documentados oficialmente viven en `ErrorCode` (abajo) — añadir uno nuevo
es seguro pero hay que registrarlo también en frontend-alignment §10.11.

### Cómo lanzar errores desde un servicio

```python
from agroflow.api.errors import ApiError, ErrorCode

raise ApiError(
    status_code=409,
    code=ErrorCode.DEVICE_HARDWARE_UID_IN_USE,
    message="Ya existe un dispositivo con este hardware_uid.",
    details={"hardware_uid": "A4:CF:..."},
)
```
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Códigos HTTP numéricos directos para evitar DeprecationWarning con versiones
# nuevas de Starlette (HTTP_422_UNPROCESSABLE_ENTITY → HTTP_422_UNPROCESSABLE_CONTENT).
HTTP_401 = 401
HTTP_403 = 403
HTTP_404 = 404
HTTP_409 = 409
HTTP_422 = 422
HTTP_500 = 500

from agroflow.core.logging import get_logger

log = get_logger(__name__)


class ErrorCode(StrEnum):
    """Códigos canónicos de error. Cualquier nuevo código se añade aquí."""

    # ---- auth ----
    AUTH_INVALID_CREDENTIALS = "auth.invalid_credentials"
    AUTH_EMAIL_TAKEN = "auth.email_taken"
    AUTH_EMAIL_AMBIGUOUS = "auth.email_ambiguous"  # email en >1 org, requiere org_slug
    AUTH_TOKEN_EXPIRED = "auth.token_expired"
    AUTH_INVALID_TOKEN = "auth.invalid_token"
    AUTH_REFRESH_REVOKED = "auth.refresh_revoked"
    AUTH_REFRESH_NOT_FOUND = "auth.refresh_not_found"
    AUTH_NOT_AUTHENTICATED = "auth.not_authenticated"
    AUTH_USER_DISABLED = "auth.user_disabled"

    # ---- validation ----
    VALIDATION_FIELD_REQUIRED = "validation.field_required"
    VALIDATION_FIELD_INVALID = "validation.field_invalid"
    VALIDATION_PASSWORD_WEAK = "validation.password_weak"

    # ---- permission ----
    PERMISSION_DENIED = "permission.denied"
    TENANT_CROSS_ORG_ACCESS = "tenant.cross_org_access"

    # ---- device ----
    DEVICE_SERIAL_IN_USE = "device.serial_in_use"
    DEVICE_HARDWARE_UID_IN_USE = "device.hardware_uid_in_use"

    # ---- sensor ----
    SENSOR_INVALID_TYPE = "sensor.invalid_type"
    SENSOR_UNIT_MISMATCH = "sensor.unit_mismatch"

    # ---- command ----
    COMMAND_DURATION_OUT_OF_RANGE = "command.duration_out_of_range"
    COMMAND_ACTUATOR_BUSY = "command.actuator_busy"
    COMMAND_NOT_CANCELLABLE = "command.not_cancellable"

    # ---- idempotency ----
    IDEMPOTENCY_KEY_CONFLICT = "idempotency.key_conflict"

    # ---- generic ----
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    SERVER_ERROR = "server.unexpected"


class ApiError(Exception):
    """Excepción canónica del backend. La capa HTTP la traduce a JSON."""

    def __init__(
        self,
        *,
        status_code: int,
        code: ErrorCode | str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = str(code)
        self.message = message
        self.details = details


def _request_id(request: Request) -> str | None:
    """Lee `request.state.request_id` si el middleware ya lo asignó."""
    return getattr(request.state, "request_id", None)


def _body(
    code: str,
    message: str,
    request_id: str | None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if request_id is not None:
        body["error"]["requestId"] = request_id
    if details is not None:
        body["error"]["details"] = details
    return body


async def _api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    log.warning(
        "api_error",
        code=exc.code,
        message=exc.message,
        status_code=exc.status_code,
        request_id=_request_id(request),
        path=request.url.path,
    )
    return JSONResponse(
        status_code=exc.status_code,
        content=_body(exc.code, exc.message, _request_id(request), exc.details),
    )


async def _http_exception_handler(
    request: Request,
    exc: StarletteHTTPException,
) -> JSONResponse:
    """Captura `HTTPException` de FastAPI/Starlette y la encaja en el shape."""
    code_by_status: dict[int, str] = {
        HTTP_401: ErrorCode.AUTH_NOT_AUTHENTICATED.value,
        HTTP_403: ErrorCode.PERMISSION_DENIED.value,
        HTTP_404: ErrorCode.NOT_FOUND.value,
        HTTP_409: ErrorCode.CONFLICT.value,
    }
    code = code_by_status.get(exc.status_code, f"http.{exc.status_code}")
    message = exc.detail if isinstance(exc.detail, str) else "HTTP error"
    return JSONResponse(
        status_code=exc.status_code,
        content=_body(code, message, _request_id(request)),
    )


async def _validation_error_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Pydantic / FastAPI validation → 422 con detalles."""
    details = {"errors": jsonable_encoder(exc.errors())}
    log.info(
        "validation_error",
        request_id=_request_id(request),
        path=request.url.path,
        errors=details["errors"],
    )
    return JSONResponse(
        status_code=HTTP_422,
        content=_body(
            ErrorCode.VALIDATION_FIELD_INVALID.value,
            "Validación de entrada fallida.",
            _request_id(request),
            details,
        ),
    )


async def _unhandled_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    log.exception(
        "unhandled_exception",
        request_id=_request_id(request),
        path=request.url.path,
        exc_type=type(exc).__name__,
    )
    return JSONResponse(
        status_code=HTTP_500,
        content=_body(
            ErrorCode.SERVER_ERROR.value,
            "Error interno del servidor.",
            _request_id(request),
        ),
    )


def register_error_handlers(app: FastAPI) -> None:
    """Inscribe todos los handlers en la app FastAPI."""
    app.add_exception_handler(ApiError, _api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled_exception_handler)


__all__ = [
    "ApiError",
    "ErrorCode",
    "register_error_handlers",
]
