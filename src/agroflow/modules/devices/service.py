"""Logica de negocio para devices: registro + CRUD basico.

El endpoint /v1/devices/register:
  1. Valida hardware_uid unico global, serial unico por org.
  2. Carga el template (preset global o custom de la org).
  3. Genera mqtt_username + mqtt_password.
  4. Persiste Device + Sensors derivados del sensor_blueprint del template.
  5. Devuelve mqtt_password una sola vez en claro.

NO toca el archivo de Mosquitto en esta fase (Fase 3).
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.logging import get_logger
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.devices.models import Device, Sensor, SensorType
from agroflow.modules.devices.mqtt_password import hash_mqtt_password
from agroflow.modules.devices.repository import DeviceRepository
from agroflow.modules.devices.schemas import (
    DeviceCredentialsOut,
    DeviceOut,
    DevicePatchIn,
    DeviceRegisterIn,
    DeviceRegisterOut,
    SensorAddIn,
    SensorBriefOut,
    SensorCreatedOut,
)
from agroflow.modules.devices.template_repository import DeviceTemplateRepository
from agroflow.modules.farms.repository import FarmRepository
from agroflow.modules.farms.zone_repository import ZoneRepository
from agroflow.modules.identity.models import User

log = get_logger(__name__)

_WRITE_ROLES = {"owner", "admin"}


# ------------------------ helpers para hardware_uid / mqtt ----------------


def _hex_to_bytes(hex_str: str) -> bytes:
    """Convierte 'A4:CF:12:3B:8E:F0' a b'\\xa4\\xcf\\x12\\x3b\\x8e\\xf0'."""
    return bytes.fromhex(hex_str.replace(":", ""))


def _bytes_to_hex(b: bytes | None) -> str | None:
    if b is None:
        return None
    hx = b.hex().upper()
    return ":".join(hx[i : i + 2] for i in range(0, len(hx), 2))


def _mqtt_username_for(device_id: uuid.UUID) -> str:
    """`dev_<12chars del UUID>` — alineado con frontend-alignment.md §6.4."""
    return f"dev_{device_id.hex[:12]}"


def _generate_mqtt_password() -> str:
    """32 bytes random base64-urlsafe = 43 chars."""
    return secrets.token_urlsafe(32)


# ------------------------ DTO mapper -------------------------------------


def _device_to_out(device: Device) -> DeviceOut:
    return DeviceOut(
        id=device.id,
        org_id=device.org_id,
        serial=device.serial,
        name=device.name,
        type=device.type,  # type: ignore[arg-type]
        role=device.role,  # type: ignore[arg-type]
        transport=device.transport,  # type: ignore[arg-type]
        firmware=device.firmware,
        hardware_uid_hex=_bytes_to_hex(device.hardware_uid),
        template_id=device.template_id,
        mqtt_username=device.mqtt_username,
        status=device.status,  # type: ignore[arg-type]
        last_seen_at=device.last_seen_at,
        meta_json=device.meta_json,
        created_at=device.created_at,
        updated_at=device.updated_at,
    )


def _sensor_to_brief(sensor: Sensor) -> SensorBriefOut:
    return SensorBriefOut(
        id=sensor.id,
        sensor_type=sensor.sensor_type,
        unit=sensor.unit,
        name=sensor.name,
    )


def _sensor_to_created(sensor: Sensor) -> SensorCreatedOut:
    return SensorCreatedOut(
        id=sensor.id,
        sensor_type=sensor.sensor_type,
        sensor_type_id=sensor.sensor_type_id,
        unit=sensor.unit,
        name=sensor.name,
        device_id=sensor.device_id,
        zone_id=sensor.zone_id,
        created_at=sensor.created_at,
    )


# ------------------------ Service ----------------------------------------


class DeviceService:
    def __init__(
        self,
        repo: DeviceRepository | None = None,
        template_repo: DeviceTemplateRepository | None = None,
        farm_repo: FarmRepository | None = None,
        zone_repo: ZoneRepository | None = None,
    ) -> None:
        self.repo = repo or DeviceRepository()
        self.template_repo = template_repo or DeviceTemplateRepository()
        self.farm_repo = farm_repo or FarmRepository()
        self.zone_repo = zone_repo or ZoneRepository()

    # ========================================================= REGISTER

    async def register(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: DeviceRegisterIn,
    ) -> DeviceRegisterOut:
        self._ensure_can_write(user)

        # 1. Verificar template visible
        template = await self.template_repo.get_by_id(
            db, template_id=payload.template_id, org_id=user.org_id
        )
        if template is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Plantilla de device no encontrada o no visible.",
            )

        # 2. Verificar hardware_uid unico global
        hw_uid = _hex_to_bytes(payload.hardware_uid_hex)
        if await self.repo.hardware_uid_exists(db, hardware_uid=hw_uid):
            raise ApiError(
                status_code=409,
                code=ErrorCode.DEVICE_HARDWARE_UID_IN_USE,
                message="Ya existe un dispositivo con ese hardware_uid.",
            )

        # 3. Verificar serial unico por org
        if await self.repo.serial_in_org_exists(
            db, org_id=user.org_id, serial=payload.serial
        ):
            raise ApiError(
                status_code=409,
                code=ErrorCode.DEVICE_SERIAL_IN_USE,
                message="Ya existe un device con ese serial en tu organizacion.",
            )

        # 4. Si se asigno zone, validar que pertenezca a la org
        if payload.zone_id is not None:
            zone = await self.zone_repo.get_by_id(
                db, zone_id=payload.zone_id, org_id=user.org_id
            )
            if zone is None:
                raise ApiError(
                    status_code=404,
                    code=ErrorCode.NOT_FOUND,
                    message="Zona indicada no existe en tu organizacion.",
                )

        # 5. Resolver defaults desde template
        transport = payload.transport
        if transport is None:
            transports = template.hardware_json.get("connectivity", []) if template.hardware_json else []
            for t in ("wifi", "lora", "ethernet", "ble"):
                if t in transports:
                    transport = t  # type: ignore[assignment]
                    break
            if transport is None:
                transport = "wifi"

        role = payload.role
        if role is None:
            role = (template.suggested_roles[0] if template.suggested_roles else "sensors")  # type: ignore[assignment]

        sensors_blueprint: list[dict[str, Any]] = []
        if template.sensor_blueprint:
            sensors_blueprint = list(
                template.sensor_blueprint.get("default_sensors", [])
            )

        # 6. Generar mqtt creds. mqtt_username depende del device_id;
        # como UUIDv7 lo genera SQLAlchemy con default, generamos uno aqui
        # y se lo pasamos explicito para tenerlo a mano.
        from agroflow.core.ids import new_uuid7
        device_id = new_uuid7()
        mqtt_username = _mqtt_username_for(device_id)
        mqtt_password = _generate_mqtt_password()

        # 7. Persistir
        device_fields = {
            "id": device_id,
            "org_id": user.org_id,
            "serial": payload.serial,
            "name": payload.name,
            "type": template.device_kind,
            "firmware": payload.firmware,
            "role": role,
            "transport": transport,
            "hardware_uid": hw_uid,
            "template_id": template.id,
            "meta_json": payload.meta or None,
            "mqtt_username": mqtt_username,
            "mqtt_password_hash": hash_mqtt_password(mqtt_password),
            "status": "provisioned",
        }
        device, sensors = await self.repo.create_with_sensors(
            db,
            device_fields=device_fields,
            sensors_blueprint=sensors_blueprint,
            zone_id=payload.zone_id,
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="device.register",
            entity="device", entity_id=device.id,
            actor_type="user", actor_id=user.id,
            payload={
                "serial": device.serial,
                "hardware_uid_hex": _bytes_to_hex(device.hardware_uid),
                "template_id": str(template.id),
                "sensors_count": len(sensors),
                "zone_id": str(payload.zone_id) if payload.zone_id else None,
            },
        )
        await db.commit()

        log.info(
            "device_registered",
            device_id=str(device.id),
            serial=device.serial,
            template_id=str(template.id),
            sensors=len(sensors),
        )

        return DeviceRegisterOut(
            device=_device_to_out(device),
            sensors=[_sensor_to_brief(s) for s in sensors],
            mqtt_username=mqtt_username,
            mqtt_password=mqtt_password,
        )

    # ============================================================ READ

    async def list_devices(
        self, db: AsyncSession, *, user: User
    ) -> list[DeviceOut]:
        items = await self.repo.list_by_org(db, org_id=user.org_id)
        return [_device_to_out(d) for d in items]

    async def get_device(
        self, db: AsyncSession, *, user: User, device_id: uuid.UUID
    ) -> DeviceOut:
        device = await self._get_or_404(db, user=user, device_id=device_id)
        return _device_to_out(device)

    # ============================================================ PATCH

    async def patch_device(
        self,
        db: AsyncSession,
        *,
        user: User,
        device_id: uuid.UUID,
        payload: DevicePatchIn,
    ) -> DeviceOut:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, device_id=device_id)
        data = payload.model_dump(exclude_unset=True)
        changes: dict[str, Any] = {}
        if "name" in data: changes["name"] = data["name"]
        if "firmware" in data: changes["firmware"] = data["firmware"]
        if "role" in data: changes["role"] = data["role"]
        if "status" in data: changes["status"] = data["status"]
        if "meta" in data: changes["meta_json"] = data["meta"]

        device = await self.repo.update_fields(
            db, device_id=device_id, org_id=user.org_id, changes=changes
        )
        await db.commit()
        assert device is not None
        return _device_to_out(device)

    # ============================================================ DELETE

    async def delete_device(
        self, db: AsyncSession, *, user: User, device_id: uuid.UUID
    ) -> None:
        self._ensure_can_write(user)
        await self._get_or_404(db, user=user, device_id=device_id)
        await self.repo.hard_delete(
            db, device_id=device_id, org_id=user.org_id
        )
        await db.commit()
        log.info("device_deleted", device_id=str(device_id))

    # =================================================== ROTATE CREDENTIALS

    async def rotate_credentials(
        self, db: AsyncSession, *, user: User, device_id: uuid.UUID
    ) -> DeviceCredentialsOut:
        """Genera nueva mqtt_password para el device.

        - mqtt_username NO cambia (estable, derivado del device_id).
        - La password nueva se devuelve UNA sola vez; no se persiste.
        - El audit log queda como evidencia de la rotacion.
        - Mosquitto debe actualizarse fuera de banda con la nueva credencial.
        """
        self._ensure_can_write(user)
        device = await self._get_or_404(db, user=user, device_id=device_id)

        from datetime import datetime
        rotated_at = datetime.now(UTC)
        new_password = _generate_mqtt_password()

        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="device.credentials_rotated",
            entity="device",
            entity_id=device.id,
            actor_type="user",
            actor_id=user.id,
            payload={
                "serial": device.serial,
                "mqtt_username": device.mqtt_username,
            },
        )
        await self.repo.update_fields(
            db,
            device_id=device_id,
            org_id=user.org_id,
            changes={
                "updated_at": rotated_at,
                "mqtt_password_hash": hash_mqtt_password(new_password),
            },
        )
        await db.commit()

        log.info(
            "device_credentials_rotated",
            device_id=str(device.id),
            mqtt_username=device.mqtt_username,
        )

        return DeviceCredentialsOut(
            device_id=device.id,
            mqtt_username=device.mqtt_username,
            mqtt_password=new_password,
            rotated_at=rotated_at,
        )

    # ============================================================ ADD SENSOR

    async def add_sensor(
        self,
        db: AsyncSession,
        *,
        user: User,
        device_id: uuid.UUID,
        payload: SensorAddIn,
        idempotency_key: str | None = None,
    ) -> SensorCreatedOut:
        """Agrega un sensor a un device existente.

        Valida el `sensor_type` contra el catalogo `sensor_types` y la `unit`
        contra `unit_canonical` / `unit_aliases`. Soporta Idempotency-Key para
        deduplicar reintentos (mismo patron que commands).
        """
        self._ensure_can_write(user)
        device = await self._get_or_404(db, user=user, device_id=device_id)

        # 1. Idempotency-Key: si ya creamos un sensor con esa key en este device,
        #    devolverlo si el body coincide; si difiere, 409.
        if idempotency_key:
            prior = await self.repo.find_sensor_by_idempotency_key(
                db, device_id=device.id, idempotency_key=idempotency_key
            )
            if prior is not None:
                same = (
                    prior.sensor_type == payload.sensor_type
                    and prior.unit == payload.unit
                    and prior.name == payload.name
                    and prior.zone_id == payload.zone_id
                )
                if same:
                    return _sensor_to_created(prior)
                raise ApiError(
                    status_code=409,
                    code=ErrorCode.IDEMPOTENCY_KEY_CONFLICT,
                    message=(
                        "Idempotency-Key ya usada con un body distinto."
                    ),
                )

        # 2. sensor_type debe existir en el catalogo y estar activo.
        sensor_type = (
            await db.execute(
                select(SensorType).where(
                    SensorType.code == payload.sensor_type,
                    SensorType.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if sensor_type is None:
            raise ApiError(
                status_code=422,
                code=ErrorCode.SENSOR_INVALID_TYPE,
                message=(
                    f"sensor_type '{payload.sensor_type}' no existe o esta "
                    "inactivo en el catalogo."
                ),
            )

        # 3. unit debe coincidir con unit_canonical o estar en unit_aliases.
        allowed_units = {sensor_type.unit_canonical, *(sensor_type.unit_aliases or [])}
        allowed_units.discard(None)
        if payload.unit not in allowed_units:
            raise ApiError(
                status_code=422,
                code=ErrorCode.SENSOR_UNIT_MISMATCH,
                message=(
                    f"unit '{payload.unit}' no corresponde a "
                    f"'{payload.sensor_type}' (canonical: "
                    f"{sensor_type.unit_canonical})."
                ),
            )

        # 4. zona (si vino) debe pertenecer a la org.
        zone_id = payload.zone_id
        if zone_id is not None:
            zone = await self.zone_repo.get_by_id(
                db, zone_id=zone_id, org_id=user.org_id
            )
            if zone is None:
                raise ApiError(
                    status_code=404,
                    code=ErrorCode.NOT_FOUND,
                    message="Zona indicada no existe en tu organizacion.",
                )

        sensor = await self.repo.add_sensor(
            db,
            fields={
                "device_id": device.id,
                "zone_id": zone_id,
                "sensor_type": payload.sensor_type,
                "sensor_type_id": sensor_type.id,
                "unit": payload.unit,
                "name": payload.name,
                "calibration_json": payload.calibration,
                "notes": payload.notes,
                "idempotency_key": idempotency_key,
            },
        )

        await get_audit_service().log(
            db,
            org_id=user.org_id,
            action="sensor.create",
            entity="sensor",
            entity_id=sensor.id,
            actor_type="user",
            actor_id=user.id,
            payload={
                "device_id": str(device.id),
                "sensor_type": payload.sensor_type,
                "zone_id": str(zone_id) if zone_id else None,
            },
        )
        await db.commit()
        log.info(
            "device_sensor_added",
            device_id=str(device.id),
            sensor_id=str(sensor.id),
            sensor_type=payload.sensor_type,
        )
        return _sensor_to_created(sensor)

    # ============================================================ helpers

    async def _get_or_404(
        self, db: AsyncSession, *, user: User, device_id: uuid.UUID
    ) -> Device:
        device = await self.repo.get_by_id(
            db, device_id=device_id, org_id=user.org_id
        )
        if device is None:
            raise ApiError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="Device no encontrado.",
            )
        return device

    def _ensure_can_write(self, user: User) -> None:
        if user.role not in _WRITE_ROLES:
            raise ApiError(
                status_code=403,
                code=ErrorCode.PERMISSION_DENIED,
                message="Solo owner/admin pueden gestionar devices.",
            )



__all__ = ["DeviceService"]
