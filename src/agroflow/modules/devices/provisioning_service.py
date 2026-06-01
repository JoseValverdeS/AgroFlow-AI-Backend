"""Logica de provisioning + claim.

Dos operaciones:
1. `create_batch()` (admin): genera N codigos available para un template.
2. `claim()` (cualquier user con rol write): toma un codigo,
   verifica que este disponible, crea Device + Sensors + mqtt_creds,
   marca el provisioned como claimed.

El claim REUSA la logica de creacion de devices (create_with_sensors)
para mantener la lógica de mqtt_username/password y derivacion de
sensores del template centralizada.
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.api.errors import ApiError, ErrorCode
from agroflow.core.ids import new_uuid7
from agroflow.core.logging import get_logger
from agroflow.modules.audit.service import get_audit_service
from agroflow.modules.devices.models import Device
from agroflow.modules.devices.provisioning_models import ProvisionedDevice
from agroflow.modules.devices.provisioning_repository import ProvisioningRepository
from agroflow.modules.devices.provisioning_schemas import (
    BatchCreateIn,
    BatchCreateOut,
    ClaimDeviceIn,
    ProvisionedDeviceOut,
)
from agroflow.modules.devices.repository import DeviceRepository
from agroflow.modules.devices.schemas import (
    DeviceRegisterOut,
    SensorBriefOut,
)
from agroflow.modules.devices.template_repository import DeviceTemplateRepository
from agroflow.modules.farms.zone_repository import ZoneRepository
from agroflow.modules.identity.models import User

log = get_logger(__name__)


# Caracteres sin O/0, I/1, l/L para evitar confusion en QR + lectura humana.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_BATCH_ADMIN_ROLES = {"owner", "admin"}
_CLAIM_ROLES = {"owner", "admin"}  # quien puede dar de alta hardware


def _generate_claim_code() -> str:
    """Devuelve `AGR-XXXX-XXXX` (8 chars del alfabeto seguro)."""
    rand = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    return f"AGR-{rand[:4]}-{rand[4:]}"


def _mqtt_username_for(device_id: uuid.UUID) -> str:
    return f"dev_{device_id.hex[:12]}"


def _generate_mqtt_password() -> str:
    return secrets.token_urlsafe(32)


def _prov_to_out(p: ProvisionedDevice) -> ProvisionedDeviceOut:
    return ProvisionedDeviceOut(
        id=p.id,
        claim_code=p.claim_code,
        template_id=p.template_id,
        batch_id=p.batch_id,
        status=p.status,  # type: ignore[arg-type]
        claimed_at=p.claimed_at,
        claimed_by_user_id=p.claimed_by_user_id,
        claimed_by_org_id=p.claimed_by_org_id,
        device_id=p.device_id,
        created_at=p.created_at,
    )


class ProvisioningService:
    def __init__(
        self,
        repo: ProvisioningRepository | None = None,
        device_repo: DeviceRepository | None = None,
        template_repo: DeviceTemplateRepository | None = None,
        zone_repo: ZoneRepository | None = None,
    ) -> None:
        self.repo = repo or ProvisioningRepository()
        self.device_repo = device_repo or DeviceRepository()
        self.template_repo = template_repo or DeviceTemplateRepository()
        self.zone_repo = zone_repo or ZoneRepository()

    # ============================================================ BATCH

    async def create_batch(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: BatchCreateIn,
    ) -> BatchCreateOut:
        if user.role not in _BATCH_ADMIN_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Solo owner/admin pueden crear batches.",
            )

        template = await self.template_repo.get_by_id(
            db, template_id=payload.template_id, org_id=user.org_id
        )
        if template is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Plantilla no encontrada.",
            )

        batch_id = new_uuid7()
        # Pre-generamos codigos unicos en memoria. Si colisiona contra
        # uno existente en DB, regeneramos (probabilidad bajisima).
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        while len(rows) < payload.count:
            code = _generate_claim_code()
            if code in seen:
                continue
            existing = await self.repo.find_by_code(db, claim_code=code)
            if existing is not None:
                continue
            seen.add(code)
            rows.append({
                "claim_code": code,
                "template_id": template.id,
                "batch_id": batch_id,
                "status": "available",
                "notes": payload.notes,
            })

        created = await self.repo.bulk_create(db, rows=rows)

        await get_audit_service().log(
            db, org_id=user.org_id, action="provisioning.batch_create",
            entity="provisioning_batch", entity_id=batch_id,
            actor_type="user", actor_id=user.id,
            payload={"template_id": str(template.id), "count": payload.count},
        )
        await db.commit()
        log.info(
            "provisioning_batch_created",
            batch_id=str(batch_id),
            template_id=str(template.id),
            count=len(created),
            by=str(user.id),
        )
        return BatchCreateOut(
            batch_id=batch_id,
            count=len(created),
            items=[_prov_to_out(p) for p in created],
        )

    async def list_batch(
        self, db: AsyncSession, *, user: User, batch_id: uuid.UUID
    ) -> list[ProvisionedDeviceOut]:
        if user.role not in _BATCH_ADMIN_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Solo owner/admin pueden ver batches.",
            )
        items = await self.repo.list_by_batch(db, batch_id=batch_id)
        return [_prov_to_out(i) for i in items]

    # ============================================================ CLAIM

    async def claim(
        self,
        db: AsyncSession,
        *,
        user: User,
        payload: ClaimDeviceIn,
    ) -> DeviceRegisterOut:
        if user.role not in _CLAIM_ROLES:
            raise ApiError(
                status_code=403, code=ErrorCode.PERMISSION_DENIED,
                message="Tu rol no permite reclamar dispositivos.",
            )

        prov = await self.repo.find_by_code(db, claim_code=payload.claim_code)
        if prov is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Codigo de claim no encontrado.",
            )
        if prov.status == "voided":
            raise ApiError(
                status_code=409, code=ErrorCode.CONFLICT,
                message="Este codigo fue invalidado.",
            )
        if prov.status == "claimed":
            raise ApiError(
                status_code=409, code=ErrorCode.CONFLICT,
                message="Este codigo ya fue reclamado por otro usuario.",
            )

        # Verificar template (deberia existir; FK ondelete=RESTRICT)
        template = await self.template_repo.get_by_id(
            db, template_id=prov.template_id, org_id=user.org_id
        )
        if template is None:
            raise ApiError(
                status_code=404, code=ErrorCode.NOT_FOUND,
                message="Plantilla del dispositivo no disponible.",
            )

        # Si vino zone_id, validar que pertenece a la org
        if payload.zone_id is not None:
            zone = await self.zone_repo.get_by_id(
                db, zone_id=payload.zone_id, org_id=user.org_id,
            )
            if zone is None:
                raise ApiError(
                    status_code=404, code=ErrorCode.NOT_FOUND,
                    message="Zona indicada no existe en tu organizacion.",
                )

        # Defaults derivados del template
        transports = (
            template.hardware_json.get("connectivity", [])
            if template.hardware_json else []
        )
        transport = next(
            (t for t in ("wifi", "lora", "ethernet", "ble") if t in transports),
            "wifi",
        )
        role = (
            template.suggested_roles[0]
            if template.suggested_roles else "sensors"
        )

        sensors_blueprint: list[dict[str, Any]] = []
        if template.sensor_blueprint:
            sensors_blueprint = list(
                template.sensor_blueprint.get("default_sensors", [])
            )

        device_id = new_uuid7()
        mqtt_username = _mqtt_username_for(device_id)
        mqtt_password = _generate_mqtt_password()

        # Generamos serial automatico desde el claim_code para
        # mantener unicidad por-org sin pedirselo al usuario.
        serial_base = payload.claim_code.replace("-", "").lower()
        serial = f"claim-{serial_base}"

        device_fields: dict[str, Any] = {
            "id": device_id,
            "org_id": user.org_id,
            "serial": serial,
            "name": payload.name or f"Dispositivo {payload.claim_code}",
            "type": template.device_kind,
            "role": role,
            "transport": transport,
            "template_id": template.id,
            "mqtt_username": mqtt_username,
            "status": "provisioned",
        }
        device, sensors = await self.device_repo.create_with_sensors(
            db,
            device_fields=device_fields,
            sensors_blueprint=sensors_blueprint,
            zone_id=payload.zone_id,
        )

        await self.repo.mark_claimed(
            db,
            provisioned_id=prov.id,
            user_id=user.id,
            org_id=user.org_id,
            device_id=device.id,
        )
        await get_audit_service().log(
            db, org_id=user.org_id, action="device.claim",
            entity="device", entity_id=device.id,
            actor_type="user", actor_id=user.id,
            payload={
                "claim_code": payload.claim_code,
                "provisioned_id": str(prov.id),
                "zone_id": str(payload.zone_id) if payload.zone_id else None,
            },
        )
        await db.commit()
        log.info(
            "device_claimed",
            device_id=str(device.id),
            claim_code=payload.claim_code,
            by=str(user.id),
        )

        return DeviceRegisterOut(
            device=_device_to_out(device),
            sensors=[
                SensorBriefOut(
                    id=s.id,
                    sensor_type=s.sensor_type,
                    unit=s.unit,
                    name=s.name,
                )
                for s in sensors
            ],
            mqtt_username=mqtt_username,
            mqtt_password=mqtt_password,
        )


def _device_to_out(device: Device):
    """Reuso del mismo mapper que devices/service.py. Lo importamos
    on-demand para evitar ciclos de import."""
    from agroflow.modules.devices.service import _device_to_out as _conv
    return _conv(device)


__all__ = ["ProvisioningService"]
