"""Tests del CRUD /v1/alerts (ack/resolve/snooze/reopen)."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.modules.alerts.models import Alert

OWNER = {
    "email": "owner@org-alerts.com",
    "password": "AlertSecret-1!",
    "fullName": "Owner",
    "organizationName": "Org Alerts",
}


async def _bootstrap_with_alert(
    client: AsyncClient, db_session: AsyncSession
) -> tuple[str, str, str]:
    """Crea user + farm + zone + 1 alerta abierta en DB. Devuelve (token, zone_id, alert_id)."""
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}
    farm = (await client.post(
        "/v1/farms", headers=headers, json={"name": "Finca Alerts"},
    )).json()
    zone = (await client.post(
        f"/v1/farms/{farm['id']}/zones", headers=headers, json={"name": "Z1"},
    )).json()
    alert_id = uuid.uuid4()
    await db_session.execute(
        insert(Alert).values(
            id=alert_id,
            zone_id=uuid.UUID(zone["id"]),
            severity="high",
            category="soil_moisture_critical_low",
            message="Humedad por debajo del minimo critico",
            status="open",
        )
    )
    await db_session.commit()
    return token, zone["id"], str(alert_id)


@pytest.mark.asyncio
async def test_list_alerts_default(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, _alert = await _bootstrap_with_alert(client, db_session)
    resp = await client.get(
        "/v1/alerts", headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["status"] == "open"
    assert items[0]["severity"] == "high"


@pytest.mark.asyncio
async def test_ack_then_resolve(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, alert_id = await _bootstrap_with_alert(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}

    ack = await client.post(f"/v1/alerts/{alert_id}/ack", headers=headers)
    assert ack.status_code == 200
    assert ack.json()["status"] == "acked"
    assert ack.json()["ackAt"] is not None

    res = await client.post(f"/v1/alerts/{alert_id}/resolve", headers=headers)
    assert res.status_code == 200
    assert res.json()["status"] == "resolved"
    assert res.json()["resolvedAt"] is not None


@pytest.mark.asyncio
async def test_cannot_ack_after_resolve(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, alert_id = await _bootstrap_with_alert(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    await client.post(f"/v1/alerts/{alert_id}/resolve", headers=headers)
    resp = await client.post(f"/v1/alerts/{alert_id}/ack", headers=headers)
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_snooze_sets_until(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, alert_id = await _bootstrap_with_alert(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    resp = await client.post(
        f"/v1/alerts/{alert_id}/snooze", headers=headers,
        json={"hours": 2},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["snoozedUntil"] is not None
    # status no cambia con snooze
    assert body["status"] == "open"


@pytest.mark.asyncio
async def test_reopen_from_resolved(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, alert_id = await _bootstrap_with_alert(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    await client.post(f"/v1/alerts/{alert_id}/resolve", headers=headers)
    resp = await client.post(f"/v1/alerts/{alert_id}/reopen", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "open"
    assert body["resolvedAt"] is None


@pytest.mark.asyncio
async def test_filter_by_severity(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    token, _zone, _alert = await _bootstrap_with_alert(client, db_session)
    headers = {"Authorization": f"Bearer {token}"}
    high = await client.get("/v1/alerts?severity=high", headers=headers)
    assert high.status_code == 200
    assert len(high.json()) == 1
    low = await client.get("/v1/alerts?severity=low", headers=headers)
    assert low.status_code == 200
    assert low.json() == []
