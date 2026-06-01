"""Tests de integracion de DELETE /v1/commands/{command_id}.

Casos:
  - Happy path: comando queued -> cancel -> status cancelled (+ reason).
  - Comando en ack -> 409 command.not_cancellable.
  - Comando de otra org -> 404.
  - Rol viewer -> 403.
  - Cancelar dos veces -> segunda llamada 409.

(El test de migracion up/down se corre con la CLI de alembic en CI/manual;
la suite usa SQLite con create_all.)
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.security import create_access_token
from agroflow.modules.devices.models import Actuator, Device
from agroflow.modules.identity.models import User
from agroflow.modules.irrigation.models import Command

pytestmark = pytest.mark.asyncio


async def _bootstrap(
    client: AsyncClient, db_session: AsyncSession, *, status: str = "queued"
) -> tuple[str, uuid.UUID, uuid.UUID]:
    """Crea owner + zone + actuator + Command. Devuelve (token, org_id, cmd_id)."""
    reg = (await client.post("/v1/auth/register", json={
        "email": f"o-{uuid.uuid4().hex[:6]}@cxl.dev",
        "password": "Cxl-1234!",
        "fullName": "Owner",
        "organizationName": f"Cxl Org {uuid.uuid4().hex[:6]}",
    })).json()
    token = reg["accessToken"]
    org_id = uuid.UUID(reg["user"]["orgId"])
    headers = {"Authorization": f"Bearer {token}"}

    farm = (await client.post(
        "/v1/farms", headers=headers, json={"name": "F"}
    )).json()
    zone = (await client.post(
        f"/v1/farms/{farm['id']}/zones", headers=headers, json={"name": "Z"}
    )).json()

    device = Device(
        org_id=org_id, serial=f"SER-{uuid.uuid4().hex[:6]}", type="mcu",
        role="irrigation", transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:10]}",
    )
    db_session.add(device)
    await db_session.flush()
    actuator = Actuator(
        device_id=device.id, zone_id=uuid.UUID(zone["id"]),
        actuator_type="valve", channel=0,
    )
    db_session.add(actuator)
    await db_session.flush()
    cmd = Command(
        zone_id=uuid.UUID(zone["id"]), actuator_id=actuator.id,
        source="manual", action="on", requested_at=datetime.now(UTC),
        status=status,
    )
    db_session.add(cmd)
    await db_session.commit()
    return token, org_id, cmd.id


async def test_cancel_queued_succeeds(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _org, cmd_id = await _bootstrap(client, db_session, status="queued")
    resp = await client.request(
        "DELETE", f"/v1/commands/{cmd_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"reason": "Pi offline"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["commandId"] == str(cmd_id)
    assert body["status"] == "cancelled"
    assert body["reason"] == "Pi offline"
    assert body["cancelledAt"] is not None
    assert body["cancelledBy"] is not None


async def test_cancel_acked_returns_409(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _org, cmd_id = await _bootstrap(client, db_session, status="ack")
    resp = await client.delete(
        f"/v1/commands/{cmd_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "command.not_cancellable"


async def test_cancel_other_org_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _token, _org, cmd_id = await _bootstrap(client, db_session)
    reg_b = (await client.post("/v1/auth/register", json={
        "email": "intruso@cxl.dev", "password": "Cxl-1234!",
        "fullName": "B", "organizationName": "Org B Cxl",
    })).json()
    resp = await client.delete(
        f"/v1/commands/{cmd_id}",
        headers={"Authorization": f"Bearer {reg_b['accessToken']}"},
    )
    assert resp.status_code == 404


async def test_cancel_viewer_role_403(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _token, org_id, cmd_id = await _bootstrap(client, db_session)
    viewer = User(
        org_id=org_id, email="viewer@cxl.dev", password_hash="x",
        role="viewer", status="active",
    )
    db_session.add(viewer)
    await db_session.flush()
    await db_session.commit()
    token, _ = create_access_token(
        user_id=viewer.id, org_id=org_id, role="viewer"
    )
    resp = await client.delete(
        f"/v1/commands/{cmd_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


async def test_cancel_twice_second_is_409(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _org, cmd_id = await _bootstrap(client, db_session, status="queued")
    headers = {"Authorization": f"Bearer {token}"}
    r1 = await client.delete(f"/v1/commands/{cmd_id}", headers=headers)
    r2 = await client.delete(f"/v1/commands/{cmd_id}", headers=headers)
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "command.not_cancellable"
