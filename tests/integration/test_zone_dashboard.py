"""Tests de integracion de GET /v1/zones/{zone_id}/dashboard.

Estrategia: sembramos el mundo directamente via la AsyncSession (mas control y
menos requests que via API), commiteamos, y llamamos el endpoint con un JWT
acuñado para el usuario. El fixture `client` y `db_session` comparten el mismo
engine SQLite en memoria (StaticPool), asi que lo commiteado es visible.

Casos cubiertos:
  1. Happy path (3 sensores: ideal/warning/sin-lecturas, 1 actuador, 1 alerta,
     2 ejecuciones de regla) + verificacion de shape y threshold_status.
  2. Multi-tenancy: usuario de org B -> zona de org A -> 404.
  3. Zona inexistente -> 404.
  4. Zona vacia -> arrays vacios, 200.
  5. range invalido -> 422.
  6. Sensor value_kind='json' (vision_event) -> no_threshold, value_json
     poblado, value_num null.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from agroflow.core.security import create_access_token
from agroflow.modules.alerts.models import Alert
from agroflow.modules.devices.models import Actuator, Device, Sensor, SensorType
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.identity.models import Organization, User
from agroflow.modules.irrigation.models import Rule, RuleExecution

pytestmark = pytest.mark.asyncio


# --------------------------------------------------------------------- helpers


def _auth(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id, org_id=user.org_id, role=user.role
    )
    return {"Authorization": f"Bearer {token}"}


async def _mk_org_user(
    db: AsyncSession, *, org_name: str, email: str, role: str = "owner"
) -> tuple[Organization, User]:
    org = Organization(name=org_name, timezone="UTC")
    db.add(org)
    await db.flush()
    user = User(
        org_id=org.id,
        email=email,
        password_hash="x",  # no se usa: el token se acuña directo.
        role=role,
        status="active",
        full_name="Test User",
    )
    db.add(user)
    await db.flush()
    return org, user


async def _mk_farm_zone(
    db: AsyncSession, *, org: Organization, thresholds: dict | None
) -> tuple[Farm, Zone]:
    farm = Farm(org_id=org.id, name="Finca Test")
    db.add(farm)
    await db.flush()
    zone = Zone(
        farm_id=farm.id,
        name="Parcela Norte",
        crop_type="tomate",
        status="growing",
        thresholds_json=thresholds,
    )
    db.add(zone)
    await db.flush()
    return farm, zone


async def _mk_device(db: AsyncSession, *, org: Organization) -> Device:
    dev = Device(
        org_id=org.id,
        serial=f"SER-{uuid.uuid4().hex[:8]}",
        name="Pi Test",
        type="pi",
        role="multipurpose",
        transport="wifi",
        mqtt_username=f"dev_{uuid.uuid4().hex[:10]}",
        status="online",
    )
    db.add(dev)
    await db.flush()
    return dev


async def _mk_sensor_type(
    db: AsyncSession, *, code: str, value_kind: str, unit: str
) -> SensorType:
    st = SensorType(
        code=code,
        display_name=code,
        category="environmental",
        value_kind=value_kind,
        unit_canonical=unit,
    )
    db.add(st)
    await db.flush()
    return st


async def _mk_sensor(
    db: AsyncSession,
    *,
    device: Device,
    zone: Zone,
    sensor_type: SensorType,
    unit: str,
    name: str,
) -> Sensor:
    s = Sensor(
        device_id=device.id,
        zone_id=zone.id,
        sensor_type=sensor_type.code,
        sensor_type_id=sensor_type.id,
        unit=unit,
        name=name,
    )
    db.add(s)
    await db.flush()
    return s


async def _add_reading(
    db: AsyncSession,
    *,
    sensor: Sensor,
    zone: Zone,
    ts: datetime,
    value_num: float | None = None,
    value_json: dict | None = None,
) -> None:
    from agroflow.modules.telemetry.models import TelemetryReading

    db.add(
        TelemetryReading(
            ts=ts,
            sensor_id=sensor.id,
            zone_id=zone.id,
            value_num=value_num,
            value_json=value_json,
            quality_flag=0,
        )
    )
    await db.flush()


# Thresholds de la zona del happy path.
_THRESHOLDS = {
    "air_temperature": {
        "metric": "air_temperature",
        "unit": "C",
        "enabled": True,
        "criticalMin": 0,
        "idealMin": 18,
        "idealMax": 26,
        "criticalMax": 40,
    },
    "humidity": {
        "metric": "humidity",
        "unit": "%RH",
        "enabled": True,
        "criticalMin": 10,
        "idealMin": 40,
        "idealMax": 70,
        "criticalMax": 95,
    },
}


# ------------------------------------------------------------------ test cases


async def test_dashboard_happy_path(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _mk_org_user(
        db_session, org_name="Org A", email="a@test.dev"
    )
    _farm, zone = await _mk_farm_zone(
        db_session, org=org, thresholds=_THRESHOLDS
    )
    dev = await _mk_device(db_session, org=org)

    st_temp = await _mk_sensor_type(
        db_session, code="air_temperature", value_kind="num", unit="C"
    )
    st_hum = await _mk_sensor_type(
        db_session, code="humidity", value_kind="num", unit="%RH"
    )
    st_soil = await _mk_sensor_type(
        db_session, code="soil_moisture", value_kind="num", unit="%"
    )

    s_ideal = await _mk_sensor(
        db_session, device=dev, zone=zone, sensor_type=st_temp,
        unit="C", name="BME280 T",
    )
    s_warn = await _mk_sensor(
        db_session, device=dev, zone=zone, sensor_type=st_hum,
        unit="%RH", name="BME280 HR",
    )
    # s_noread: sensor sin lecturas (no se referencia despues, solo persiste).
    await _mk_sensor(
        db_session, device=dev, zone=zone, sensor_type=st_soil,
        unit="%", name="Suelo",
    )

    now = datetime.now(UTC)
    # ideal: 22 dentro de [18, 26]
    await _add_reading(
        db_session, sensor=s_ideal, zone=zone,
        ts=now - timedelta(minutes=5), value_num=22.0,
    )
    await _add_reading(
        db_session, sensor=s_ideal, zone=zone, ts=now, value_num=23.4,
    )
    # warning: 35 < idealMin(40) pero > criticalMin(10)
    await _add_reading(
        db_session, sensor=s_warn, zone=zone, ts=now, value_num=35.0,
    )
    # s_noread: sin lecturas.

    # actuador
    act = Actuator(
        device_id=dev.id, zone_id=zone.id, actuator_type="valve",
        name="Bomba 1", channel=0, current_state="off",
    )
    db_session.add(act)

    # regla + alerta + ejecuciones
    rule = Rule(
        zone_id=zone.id, name="Riego auto", kind="irrigation",
        source="user", enabled=True, priority=100,
        spec_json={"trigger": {"sensor_type": "soil_moisture"}},
    )
    db_session.add(rule)
    await db_session.flush()

    alert = Alert(
        zone_id=zone.id, rule_id=rule.id, severity="critical",
        category="sensor", message="Humedad baja", status="open",
        payload_json={"sensor_id": str(s_warn.id)},
    )
    db_session.add(alert)

    db_session.add_all([
        RuleExecution(
            rule_id=rule.id, started_at=now - timedelta(minutes=10),
            ended_at=now - timedelta(minutes=10), result="triggered",
            reason="humidity_below_threshold",
        ),
        RuleExecution(
            rule_id=rule.id, started_at=now - timedelta(minutes=2),
            ended_at=now - timedelta(minutes=2), result="skipped",
            reason="cooldown",
        ),
    ])
    await db_session.commit()

    resp = await client.get(
        f"/v1/zones/{zone.id}/dashboard?range=24h", headers=_auth(user)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()

    # zone meta (snake_case)
    assert body["zone"]["id"] == str(zone.id)
    assert body["zone"]["farm_id"] == str(zone.farm_id)
    assert body["zone"]["crop_type"] == "tomate"
    assert body["zone"]["thresholds_json"]["air_temperature"]["idealMin"] == 18

    # sensores: 3, ordenados por sensor_type (air_temperature, humidity, soil_)
    sensors = {s["sensor_type"]: s for s in body["sensors"]}
    assert len(body["sensors"]) == 3

    temp = sensors["air_temperature"]
    assert temp["threshold_status"] == "ideal"
    assert temp["latest"]["value_num"] == 23.4
    assert temp["latest"]["value_json"] is None
    assert temp["device_id"] == str(dev.id)
    assert temp["stats_window"]["range"] == "24h"
    assert temp["stats_window"]["count"] == 2
    assert temp["stats_window"]["min"] == 22.0
    assert temp["stats_window"]["max"] == 23.4

    hum = sensors["humidity"]
    assert hum["threshold_status"] == "warning"
    assert hum["latest"]["value_num"] == 35.0

    soil = sensors["soil_moisture"]
    assert soil["threshold_status"] == "unknown"
    assert soil["latest"] is None
    assert soil["stats_window"] is None

    # actuadores
    assert len(body["actuators"]) == 1
    assert body["actuators"][0]["actuator_type"] == "valve"
    assert body["actuators"][0]["current_state"] == "off"
    assert body["actuators"][0]["channel"] == 0

    # alertas
    assert len(body["alerts_open"]) == 1
    a = body["alerts_open"][0]
    assert a["severity"] == "critical"
    assert a["status"] == "open"
    assert a["rule_id"] == str(rule.id)
    assert a["sensor_id"] == str(s_warn.id)

    # ejecuciones de regla: 2, mas reciente primero
    assert len(body["recent_rule_executions"]) == 2
    assert body["recent_rule_executions"][0]["result"] == "skipped"
    assert body["recent_rule_executions"][1]["result"] == "triggered"
    assert body["recent_rule_executions"][0]["rule_kind"] == "irrigation"

    assert "generated_at" in body


async def test_dashboard_multitenancy_returns_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org_a, _user_a = await _mk_org_user(
        db_session, org_name="Org A2", email="a2@test.dev"
    )
    _farm, zone = await _mk_farm_zone(db_session, org=org_a, thresholds=None)
    _org_b, user_b = await _mk_org_user(
        db_session, org_name="Org B2", email="b2@test.dev"
    )
    await db_session.commit()

    resp = await client.get(
        f"/v1/zones/{zone.id}/dashboard", headers=_auth(user_b)
    )
    assert resp.status_code == 404


async def test_dashboard_unknown_zone_returns_404(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _org, user = await _mk_org_user(
        db_session, org_name="Org C", email="c@test.dev"
    )
    await db_session.commit()

    fake = "00000000-0000-7000-8000-000000000000"
    resp = await client.get(
        f"/v1/zones/{fake}/dashboard", headers=_auth(user)
    )
    assert resp.status_code == 404


async def test_dashboard_empty_zone(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _mk_org_user(
        db_session, org_name="Org D", email="d@test.dev"
    )
    _farm, zone = await _mk_farm_zone(db_session, org=org, thresholds=None)
    await db_session.commit()

    resp = await client.get(
        f"/v1/zones/{zone.id}/dashboard", headers=_auth(user)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sensors"] == []
    assert body["actuators"] == []
    assert body["alerts_open"] == []
    assert body["recent_rule_executions"] == []


async def test_dashboard_invalid_range_returns_422(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _mk_org_user(
        db_session, org_name="Org E", email="e@test.dev"
    )
    _farm, zone = await _mk_farm_zone(db_session, org=org, thresholds=None)
    await db_session.commit()

    resp = await client.get(
        f"/v1/zones/{zone.id}/dashboard?range=bogus", headers=_auth(user)
    )
    assert resp.status_code == 422


async def test_dashboard_json_sensor_no_threshold(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _mk_org_user(
        db_session, org_name="Org F", email="f@test.dev"
    )
    _farm, zone = await _mk_farm_zone(db_session, org=org, thresholds=None)
    dev = await _mk_device(db_session, org=org)
    st_vision = await _mk_sensor_type(
        db_session, code="vision_event", value_kind="json", unit="event"
    )
    s_vision = await _mk_sensor(
        db_session, device=dev, zone=zone, sensor_type=st_vision,
        unit="event", name="AI Camera",
    )
    await _add_reading(
        db_session, sensor=s_vision, zone=zone, ts=datetime.now(UTC),
        value_json={"event": "bird", "confidence": 0.92},
    )
    await db_session.commit()

    resp = await client.get(
        f"/v1/zones/{zone.id}/dashboard", headers=_auth(user)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["sensors"]) == 1
    sensor = body["sensors"][0]
    assert sensor["sensor_type"] == "vision_event"
    assert sensor["threshold_status"] == "no_threshold"
    assert sensor["latest"]["value_num"] is None
    assert sensor["latest"]["value_json"] == {"event": "bird", "confidence": 0.92}
