"""Tests de integracion de POST /v1/devices/{device_id}/rotate-credentials.

Casos:
  - Happy path: rotar -> nueva password en response + hash en DB cambia + note.
  - Device de otra org -> 404.
  - Rol operator -> 403 (solo owner/admin).
  - Rate limit: 4 llamadas seguidas -> la 4a devuelve 429.
  - La password NO aparece en el payload del audit_log.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.security import create_access_token
from agroflow.modules.devices.models import Device
from agroflow.modules.devices.mqtt_password import hash_mqtt_password
from agroflow.modules.identity.models import User

pytestmark = pytest.mark.asyncio


async def _register(client: AsyncClient, *, email: str, org: str) -> dict:
    return (await client.post("/v1/auth/register", json={
        "email": email, "password": "Rotate-1!",
        "fullName": "Owner", "organizationName": org,
    })).json()


async def _mk_device(db: AsyncSession, *, org_id: uuid.UUID) -> Device:
    dev = Device(
        org_id=org_id, serial=f"SER-{uuid.uuid4().hex[:8]}", type="pi",
        role="multipurpose", transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:10]}",
        mqtt_password_hash=hash_mqtt_password("old-password"),
        status="online",
    )
    db.add(dev)
    await db.flush()
    return dev


async def test_rotate_happy_path_changes_hash(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@rot.dev", org="Rot Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    old_hash = dev.mqtt_password_hash
    await db_session.commit()

    resp = await client.post(
        f"/v1/devices/{dev.id}/rotate-credentials",
        headers={"Authorization": f"Bearer {reg['accessToken']}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deviceId"] == str(dev.id)
    assert len(body["mqttPassword"]) >= 30
    assert "note" in body and "Mosquitto" in body["note"]

    await db_session.refresh(dev)
    assert dev.mqtt_password_hash is not None
    assert dev.mqtt_password_hash != old_hash


async def test_rotate_other_org_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg_a = await _register(client, email="a@rot.dev", org="Rot A")
    org_a = uuid.UUID(reg_a["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_a)
    await db_session.commit()

    reg_b = await _register(client, email="b@rot.dev", org="Rot B")
    resp = await client.post(
        f"/v1/devices/{dev.id}/rotate-credentials",
        headers={"Authorization": f"Bearer {reg_b['accessToken']}"},
    )
    assert resp.status_code == 404


async def test_rotate_operator_role_403(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@rotop.dev", org="Rot Op Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    operator = User(
        org_id=org_id, email="op@rotop.dev", password_hash="x",
        role="operator", status="active",
    )
    db_session.add(operator)
    await db_session.flush()
    await db_session.commit()
    token, _ = create_access_token(
        user_id=operator.id, org_id=org_id, role="operator"
    )
    resp = await client.post(
        f"/v1/devices/{dev.id}/rotate-credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


async def test_rotate_rate_limit_429_on_4th(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@rl.dev", org="RL Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {reg['accessToken']}"}

    codes = []
    for _ in range(4):
        r = await client.post(
            f"/v1/devices/{dev.id}/rotate-credentials", headers=headers
        )
        codes.append(r.status_code)
    assert codes[:3] == [200, 200, 200], codes
    assert codes[3] == 429, codes


async def test_rotate_password_not_in_audit_log(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    reg = await _register(client, email="o@audit.dev", org="Audit Rot Org")
    org_id = uuid.UUID(reg["user"]["orgId"])
    dev = await _mk_device(db_session, org_id=org_id)
    await db_session.commit()

    resp = await client.post(
        f"/v1/devices/{dev.id}/rotate-credentials",
        headers={"Authorization": f"Bearer {reg['accessToken']}"},
    )
    password = resp.json()["mqttPassword"]

    rows = (await db_session.execute(
        text(
            "SELECT CAST(payload_json AS TEXT) FROM audit_log "
            "WHERE action = 'device.credentials_rotated'"
        )
    )).scalars().all()
    assert len(rows) >= 1  # el audit de rotacion existe...
    blob = " ".join(r or "" for r in rows)
    assert password not in blob  # ...pero NUNCA contiene la password.
