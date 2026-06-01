"""Tests del CRUD /v1/alert-rules + auto-gen de reglas system."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient

from agroflow.modules.irrigation.rule_service import (
    build_system_rules_from_thresholds,
)

OWNER = {
    "email": "owner@org-rules.com",
    "password": "RuleSecret-1!",
    "fullName": "Owner",
    "organizationName": "Org Rules",
}


async def _bootstrap(client: AsyncClient) -> tuple[str, str]:
    reg = await client.post("/v1/auth/register", json=OWNER)
    token = reg.json()["accessToken"]
    farm = (await client.post(
        "/v1/farms",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Finca Rules"},
    )).json()
    return token, farm["id"]


# ============================================================ UNIT auto-gen


def test_build_system_rules_empty_thresholds() -> None:
    zone_id = uuid.uuid4()
    assert build_system_rules_from_thresholds(zone_id, None) == []
    assert build_system_rules_from_thresholds(zone_id, {}) == []


def test_build_system_rules_full_4_points() -> None:
    zone_id = uuid.uuid4()
    thresholds = {
        "soil_moisture": {
            "criticalMin": 20,
            "idealMin": 40,
            "idealMax": 70,
            "criticalMax": 85,
            "enabled": True,
            "unit": "%",
        }
    }
    rows = build_system_rules_from_thresholds(zone_id, thresholds)
    assert len(rows) == 4
    operators = {r["spec_json"]["operator"] for r in rows}
    assert operators == {"lt", "gt"}
    severities = {r["spec_json"]["severity"] for r in rows}
    assert severities == {"critical", "med"}
    categories = {r["spec_json"]["category"] for r in rows}
    assert categories == {
        "soil_moisture_critical_low",
        "soil_moisture_low",
        "soil_moisture_high",
        "soil_moisture_critical_high",
    }
    assert all(r["source"] == "system" for r in rows)
    assert all(r["kind"] == "alert" for r in rows)


def test_build_system_rules_skip_disabled() -> None:
    zone_id = uuid.uuid4()
    thresholds = {
        "soil_moisture": {
            "criticalMin": 20, "criticalMax": 85, "enabled": False,
        }
    }
    assert build_system_rules_from_thresholds(zone_id, thresholds) == []


def test_build_system_rules_partial_only_max() -> None:
    zone_id = uuid.uuid4()
    thresholds = {
        "air_temperature": {
            "idealMax": 30,
            "criticalMax": 38,
            "enabled": True,
        }
    }
    rows = build_system_rules_from_thresholds(zone_id, thresholds)
    assert len(rows) == 2
    assert all(r["spec_json"]["operator"] == "gt" for r in rows)


# ============================================================ HTTP CRUD


@pytest.mark.asyncio
async def test_create_user_alert_rule(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={"name": "Parcela Rules"},
    )).json()

    resp = await client.post(
        f"/v1/zones/{zone['id']}/alert-rules",
        headers=headers,
        json={
            "name": "Humedad muy baja",
            "enabled": True,
            "priority": 50,
            "spec": {
                "sensor_type": "soil_moisture",
                "operator": "lt",
                "threshold": 25.0,
                "severity": "high",
                "category": "moisture_critical_low",
            },
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source"] == "user"
    assert body["kind"] == "alert"
    assert body["spec"]["operator"] == "lt"


@pytest.mark.asyncio
async def test_zone_with_thresholds_creates_system_rules(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={
            "name": "Parcela con umbrales",
            "thresholds": {
                "soil_moisture": {
                    "criticalMin": 20,
                    "idealMin": 40,
                    "idealMax": 70,
                    "criticalMax": 85,
                    "enabled": True,
                    "unit": "%",
                }
            },
        },
    )).json()

    rules = (await client.get(
        f"/v1/zones/{zone['id']}/alert-rules", headers=headers,
    )).json()
    assert len(rules) == 4
    assert all(r["source"] == "system" for r in rules)


@pytest.mark.asyncio
async def test_patch_zone_thresholds_regenerates_rules(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={
            "name": "Parcela",
            "thresholds": {
                "soil_moisture": {"criticalMin": 20, "criticalMax": 85, "enabled": True},
            },
        },
    )).json()

    rules_v1 = (await client.get(
        f"/v1/zones/{zone['id']}/alert-rules", headers=headers,
    )).json()
    assert len(rules_v1) == 2

    # Cambiar a otra metrica
    await client.patch(
        f"/v1/zones/{zone['id']}",
        headers=headers,
        json={
            "thresholds": {
                "air_temperature": {
                    "criticalMin": 5, "criticalMax": 38, "enabled": True,
                }
            }
        },
    )

    rules_v2 = (await client.get(
        f"/v1/zones/{zone['id']}/alert-rules", headers=headers,
    )).json()
    assert len(rules_v2) == 2
    assert all(r["spec"]["sensor_type"] == "air_temperature" for r in rules_v2)


@pytest.mark.asyncio
async def test_cannot_delete_system_rule(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={
            "name": "Parcela",
            "thresholds": {
                "soil_moisture": {"criticalMin": 20, "enabled": True},
            },
        },
    )).json()
    rules = (await client.get(
        f"/v1/zones/{zone['id']}/alert-rules", headers=headers,
    )).json()
    sys_rule_id = rules[0]["id"]
    resp = await client.delete(
        f"/v1/alert-rules/{sys_rule_id}", headers=headers,
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "permission.denied"


@pytest.mark.asyncio
async def test_system_rule_only_enabled_editable(client: AsyncClient) -> None:
    token, farm_id = await _bootstrap(client)
    headers = {"Authorization": f"Bearer {token}"}
    zone = (await client.post(
        f"/v1/farms/{farm_id}/zones",
        headers=headers,
        json={
            "name": "Parcela",
            "thresholds": {
                "soil_moisture": {"criticalMin": 20, "enabled": True},
            },
        },
    )).json()
    rules = (await client.get(
        f"/v1/zones/{zone['id']}/alert-rules", headers=headers,
    )).json()
    sys_id = rules[0]["id"]

    # Toggle enabled OK
    resp = await client.patch(
        f"/v1/alert-rules/{sys_id}",
        headers=headers,
        json={"enabled": False},
    )
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False

    # Editar nombre o spec → 403
    bad = await client.patch(
        f"/v1/alert-rules/{sys_id}",
        headers=headers,
        json={"name": "Hackeado"},
    )
    assert bad.status_code == 403
