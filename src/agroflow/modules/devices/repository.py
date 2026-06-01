"""Acceso a datos para Device + Sensor."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.devices.models import Device, Sensor


class DeviceRepository:
    async def get_by_id(
        self, db: AsyncSession, *, device_id: uuid.UUID, org_id: uuid.UUID
    ) -> Device | None:
        stmt = select(Device).where(
            Device.id == device_id, Device.org_id == org_id
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def list_by_org(
        self, db: AsyncSession, *, org_id: uuid.UUID
    ) -> list[Device]:
        stmt = select(Device).where(Device.org_id == org_id).order_by(
            Device.created_at.desc()
        )
        return list((await db.execute(stmt)).scalars().all())

    async def hardware_uid_exists(
        self, db: AsyncSession, *, hardware_uid: bytes
    ) -> bool:
        stmt = select(Device.id).where(Device.hardware_uid == hardware_uid)
        return (await db.execute(stmt)).scalar_one_or_none() is not None

    async def serial_in_org_exists(
        self, db: AsyncSession, *, org_id: uuid.UUID, serial: str
    ) -> bool:
        stmt = select(Device.id).where(
            Device.org_id == org_id, Device.serial == serial
        )
        return (await db.execute(stmt)).scalar_one_or_none() is not None

    async def create_with_sensors(
        self,
        db: AsyncSession,
        *,
        device_fields: dict[str, Any],
        sensors_blueprint: list[dict[str, Any]],
        zone_id: uuid.UUID | None,
    ) -> tuple[Device, list[Sensor]]:
        device = Device(**device_fields)
        db.add(device)
        await db.flush()

        sensors: list[Sensor] = []
        for spec in sensors_blueprint:
            sensor = Sensor(
                device_id=device.id,
                zone_id=zone_id,
                sensor_type=spec["sensor_type"],
                unit=spec["unit"],
                name=spec.get("name"),
            )
            db.add(sensor)
            sensors.append(sensor)
        await db.flush()
        return device, sensors

    async def find_sensor_by_idempotency_key(
        self,
        db: AsyncSession,
        *,
        device_id: uuid.UUID,
        idempotency_key: str,
    ) -> Sensor | None:
        """Sensor previo creado con esa Idempotency-Key en el mismo device."""
        stmt = select(Sensor).where(
            Sensor.device_id == device_id,
            Sensor.idempotency_key == idempotency_key,
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def add_sensor(
        self, db: AsyncSession, *, fields: dict[str, Any]
    ) -> Sensor:
        sensor = Sensor(**fields)
        db.add(sensor)
        await db.flush()
        return sensor

    async def update_fields(
        self,
        db: AsyncSession,
        *,
        device_id: uuid.UUID,
        org_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> Device | None:
        if not changes:
            return await self.get_by_id(db, device_id=device_id, org_id=org_id)
        changes = {**changes, "updated_at": datetime.now(UTC)}
        await db.execute(
            update(Device)
            .where(Device.id == device_id, Device.org_id == org_id)
            .values(**changes)
        )
        return await self.get_by_id(db, device_id=device_id, org_id=org_id)

    async def hard_delete(
        self, db: AsyncSession, *, device_id: uuid.UUID, org_id: uuid.UUID
    ) -> bool:
        # Cascade en Sensor / Actuator via FK ondelete="CASCADE".
        result = await db.execute(
            delete(Device).where(Device.id == device_id, Device.org_id == org_id)
        )
        return result.rowcount > 0


__all__ = ["DeviceRepository"]
