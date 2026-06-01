"""Entry point del backend AgroFlow AI.

Crea la app FastAPI, registra middleware/handlers/routers y expone
`/health`. El lifespan dispone los recursos del proceso (engine DB,
logging).

Para correr en desarrollo:

    uvicorn agroflow.main:app --reload --host 0.0.0.0 --port 8000

En produccion usar gunicorn + uvicorn workers, p.ej.:

    gunicorn agroflow.main:app -k uvicorn.workers.UvicornWorker -w 4
"""

from __future__ import annotations

import html as html_lib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from sqlalchemy import text

# Importar `agroflow.models` asegura que TODOS los modelos ORM esten
# registrados en `Base.metadata` antes de cualquier query.
from agroflow import models as _models_registry  # noqa: F401
from agroflow.api.errors import register_error_handlers
from agroflow.api.metrics_router import router as metrics_router
from agroflow.api.middleware import AccessLogMiddleware, RequestIDMiddleware
from agroflow.api.security_headers import SecurityHeadersMiddleware
from agroflow.config import settings
from agroflow.core.db import engine
from agroflow.core.logging import configure_logging, get_logger
from agroflow.core.scheduler import (
    register_interval_job,
    start_scheduler,
    stop_scheduler,
)
from agroflow.modules.alerts.router import router as alerts_router
from agroflow.modules.audit.router import router as audit_router
from agroflow.modules.devices.actuator_router import (
    nested_router as actuators_nested_router,
)
from agroflow.modules.devices.actuator_router import router as actuators_router
from agroflow.modules.devices.provisioning_router import (
    claim_router as devices_claim_router,
)
from agroflow.modules.devices.provisioning_router import (
    provisioning_router,
)
from agroflow.modules.devices.router import router as devices_router
from agroflow.modules.devices.template_router import router as templates_router
from agroflow.modules.farms.router import farms_router
from agroflow.modules.farms.zone_router import nested_router as zones_nested_router
from agroflow.modules.farms.zone_router import zones_router
from agroflow.modules.identity.jobs import (
    SESSIONS_PURGE_INTERVAL_S,
    purge_expired_sessions_job,
)
from agroflow.modules.identity.router import auth_router, me_router
from agroflow.modules.irrigation.command_router import router as commands_router
from agroflow.modules.irrigation.irrigation_rule_router import (
    nested_router as irrigation_rules_nested_router,
)
from agroflow.modules.irrigation.irrigation_rule_router import (
    router as irrigation_rules_router,
)
from agroflow.modules.irrigation.jobs import (
    COMMAND_TTL_MIN,
    expire_stale_commands_job,
)
from agroflow.modules.irrigation.rule_router import (
    nested_router as alert_rules_nested_router,
)
from agroflow.modules.irrigation.rule_router import router as alert_rules_router
from agroflow.modules.telemetry.publisher import get_publisher
from agroflow.modules.telemetry.router import router as telemetry_router
from agroflow.modules.telemetry.subscriber import get_subscriber

log = get_logger(__name__)


# Plantilla HTML de la landing publica.
_LANDING_HTML = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>AgroFlow AI Backend</title>
<style>
  :root {{
    --bg: #0d1117;
    --bg-card: #161b22;
    --border: #30363d;
    --text: #c9d1d9;
    --text-dim: #8b949e;
    --accent: #2ea043;
    --link: #58a6ff;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  .container {{ max-width: 1040px; margin: 0 auto; padding: 32px 20px 64px; }}
  header {{ display: flex; align-items: center; justify-content: space-between; padding-bottom: 24px; border-bottom: 1px solid var(--border); margin-bottom: 32px; flex-wrap: wrap; gap: 12px; }}
  .brand {{ font-size: 24px; font-weight: 600; }}
  .brand span.accent {{ color: var(--accent); }}
  .brand .sub {{ font-size: 14px; color: var(--text-dim); font-weight: 400; margin-left: 6px; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; text-transform: uppercase; background: {badge_color}; color: #fff; }}
  h2 {{ font-size: 18px; margin: 0 0 12px; color: var(--text); font-weight: 600; }}
  .card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; padding: 20px; margin-bottom: 16px; }}
  .grid {{ display: grid; gap: 16px; grid-template-columns: 1fr 1fr; }}
  .stats-grid {{ display: grid; gap: 12px; grid-template-columns: repeat(4, 1fr); }}
  @media (max-width: 720px) {{
    .grid {{ grid-template-columns: 1fr; }}
    .stats-grid {{ grid-template-columns: repeat(2, 1fr); }}
  }}
  .stat {{ background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 14px; text-align: center; }}
  .stat .num {{ font-size: 26px; font-weight: 600; color: var(--accent); display: block; }}
  .stat .lbl {{ font-size: 12px; color: var(--text-dim); text-transform: uppercase; letter-spacing: 0.5px; margin-top: 4px; display: block; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  th, td {{ text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); vertical-align: top; }}
  tr:last-child td {{ border-bottom: 0; }}
  th {{ color: var(--text-dim); font-weight: 500; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px; }}
  td.mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 13px; }}
  a {{ color: var(--link); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .key {{ color: var(--text-dim); font-size: 13px; }}
  .val {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: var(--text); font-size: 13px; }}
  .dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--accent); margin-right: 6px; vertical-align: middle; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 10px; background: var(--bg); border: 1px solid var(--border); font-size: 11px; color: var(--text-dim); margin: 1px 2px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
  .pill.kind {{ background: rgba(46,160,67,0.15); color: var(--accent); border-color: rgba(46,160,67,0.3); }}
  .empty {{ color: var(--text-dim); font-style: italic; font-size: 13px; }}
  footer {{ margin-top: 40px; padding-top: 20px; border-top: 1px solid var(--border); color: var(--text-dim); font-size: 13px; }}
  code {{ background: var(--bg); padding: 2px 6px; border-radius: 4px; font-size: 13px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
  p {{ margin: 0 0 8px; }}
</style>
</head>
<body>
<div class="container">

  <header>
    <div class="brand">Agro<span class="accent">Flow</span> AI<span class="sub">Backend</span></div>
    <span class="badge">{env}</span>
  </header>

  <div class="grid">
    <div class="card">
      <h2><span class="dot"></span>Servicio</h2>
      <table>
        <tr><td class="key">version</td><td class="val">{version}</td></tr>
        <tr><td class="key">env</td><td class="val">{env}</td></tr>
        <tr><td class="key">log_level</td><td class="val">{log_level}</td></tr>
        <tr><td class="key">api</td><td class="val">FastAPI + uvicorn</td></tr>
        <tr><td class="key">db</td><td class="val">TimescaleDB / PG16</td></tr>
        <tr><td class="key">broker</td><td class="val">Mosquitto 2 (MQTT 1883)</td></tr>
      </table>
    </div>

    <div class="card">
      <h2>Verificaciones</h2>
      <table>
        <tr><td><a href="/health">/health</a></td><td class="key">Estado app + DB</td></tr>
        <tr><td><a href="/metrics">/metrics</a></td><td class="key">Prometheus</td></tr>
        <tr><td><a href="/docs">/docs</a></td><td class="key">Swagger UI interactivo</td></tr>
        <tr><td><a href="/openapi.json">/openapi.json</a></td><td class="key">OpenAPI 3 spec</td></tr>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>Estadisticas del sistema {stats_note}</h2>
    <div class="stats-grid">
      <div class="stat"><span class="num">{stat_orgs}</span><span class="lbl">organizaciones</span></div>
      <div class="stat"><span class="num">{stat_users}</span><span class="lbl">usuarios</span></div>
      <div class="stat"><span class="num">{stat_devices}</span><span class="lbl">devices</span></div>
      <div class="stat"><span class="num">{stat_sensors}</span><span class="lbl">sensores</span></div>
      <div class="stat"><span class="num">{stat_actuators}</span><span class="lbl">actuadores</span></div>
      <div class="stat"><span class="num">{stat_templates}</span><span class="lbl">tipos hw</span></div>
      <div class="stat"><span class="num">{stat_farms}</span><span class="lbl">fincas</span></div>
      <div class="stat"><span class="num">{stat_zones}</span><span class="lbl">zonas</span></div>
    </div>
    <p style="margin-top:14px;color:var(--text-dim);font-size:12px">
      Conteos agregados a nivel sistema. No exponen ningun dato identificable de
      organizaciones o usuarios. Actualizan en cada visita.
    </p>
  </div>

  <div class="card">
    <h2>Hardware soportado (Device Templates)</h2>
    {templates_table}
    <p style="margin-top:12px;color:var(--text-dim);font-size:12px">
      Estos son los tipos de hardware que tu backend conoce hoy. Para agregar uno
      nuevo: <code>POST /v1/device-templates</code>. Ver detalles en <a href="/docs">/docs</a>.
    </p>
  </div>

  <div class="card">
    <h2>Endpoints principales</h2>
    <table>
      <thead>
        <tr><th style="width:80px">Metodo</th><th>Path</th><th>Descripcion</th></tr>
      </thead>
      <tbody>
        <tr><td><code>POST</code></td><td class="mono">/v1/auth/register</td><td>Registrar usuario + organizacion</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/auth/login</td><td>Login (email + password)</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/auth/refresh</td><td>Renovar tokens</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/me</td><td>Datos del usuario actual</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/farms</td><td>Listar fincas</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/farms</td><td>Crear finca</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/farms/{{farm_id}}/zones</td><td>Crear zona con thresholds</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/device-templates</td><td>Definir tipo de hardware</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/provisioning/batches</td><td>Generar codigos AGR-XXXX-XXXX</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/devices/claim</td><td>Reclamar device con codigo</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/devices</td><td>Listar devices de la org</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/alerts</td><td>Listar alertas abiertas</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/telemetry/history</td><td>Series temporales agregadas</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/telemetry/latest</td><td>Ultima lectura por sensor</td></tr>
        <tr><td><code>POST</code></td><td class="mono">/v1/commands</td><td>Enviar comando a actuador</td></tr>
        <tr><td><code>GET</code></td><td class="mono">/v1/audit-logs</td><td>Bitacora de eventos</td></tr>
      </tbody>
    </table>
    <p style="margin-top:12px;color:var(--text-dim);font-size:13px">
      Lista completa con ejemplos y schemas: <a href="/docs">/docs</a>.
    </p>
  </div>

  <div class="card">
    <h2>Conectividad MQTT</h2>
    <table>
      <tr><td class="key">Host publico</td><td class="val">agroflow-mqtt.fly.dev</td></tr>
      <tr><td class="key">Puerto</td><td class="val">1883 (TCP, sin TLS por ahora)</td></tr>
      <tr><td class="key">Topic publish</td><td class="val">agroflow/&lt;org&gt;/&lt;farm&gt;/&lt;zone&gt;/&lt;sensor&gt;/reading</td></tr>
      <tr><td class="key">Topic command</td><td class="val">agroflow/&lt;org&gt;/&lt;farm&gt;/&lt;zone&gt;/&lt;act&gt;/command</td></tr>
      <tr><td class="key">Auth</td><td class="val">credenciales por device (al hacer claim) o usuario broker</td></tr>
    </table>
  </div>

  <div class="card">
    <h2>Para desarrolladores</h2>
    <p style="color:var(--text-dim);font-size:14px">
      Autenticacion: enviar <code>Authorization: Bearer &lt;access_token&gt;</code> en cada request.
      El token se obtiene de <code>/v1/auth/login</code> o <code>/v1/auth/register</code>.
      Vida util: <strong>15 min</strong> access, <strong>30 dias</strong> refresh.
    </p>
    <p style="color:var(--text-dim);font-size:14px">
      Responses en formato JSON con campos en <code>camelCase</code>.
      Los IDs son UUID v7 (ordenables por tiempo de creacion).
    </p>
    <p style="color:var(--text-dim);font-size:14px">
      Rate limits: <code>auth/register</code> 5/min, <code>auth/login</code> 10/min,
      <code>devices/claim</code> 5/min por IP. <code>429 Too Many Requests</code> indica limite alcanzado.
    </p>
  </div>

  <footer>
    AgroFlow AI &middot; Backend desplegado en Fly.io (region dfw) &middot;
    Si ves algo raro: <a href="/health">/health</a> primero.
  </footer>

</div>
</body>
</html>
"""


def _format_templates_table(rows: list[dict[str, Any]]) -> str:
    """Renderiza la tabla HTML del catalogo de Device Templates."""
    if not rows:
        return (
            '<p class="empty">Aun no hay tipos de hardware registrados. '
            'Crea el primero con <code>POST /v1/device-templates</code>.</p>'
        )

    parts = [
        '<table>',
        '<thead><tr>',
        '<th>Display name</th>',
        '<th>Vendor</th>',
        '<th>Modelo</th>',
        '<th>Tipo</th>',
        '<th>Sensores / perifericos</th>',
        '</tr></thead>',
        '<tbody>',
    ]
    for r in rows:
        peripherals = r.get("peripherals_json") or {}
        sensors = peripherals.get("sensors") or []
        if isinstance(sensors, dict):
            sensors = list(sensors.keys())
        sensor_pills = "".join(
            f'<span class="pill">{html_lib.escape(str(s))}</span>'
            for s in sensors
        ) or '<span class="empty">-</span>'

        parts.append(
            "<tr>"
            f'<td>{html_lib.escape(str(r.get("display_name") or "-"))}</td>'
            f'<td class="mono">{html_lib.escape(str(r.get("vendor") or "-"))}</td>'
            f'<td class="mono">{html_lib.escape(str(r.get("model_code") or "-"))}</td>'
            f'<td><span class="pill kind">{html_lib.escape(str(r.get("device_kind") or "-"))}</span></td>'
            f"<td>{sensor_pills}</td>"
            "</tr>"
        )
    parts.append("</tbody></table>")
    return "".join(parts)


async def _gather_landing_stats() -> dict[str, Any]:
    """Cuenta agregados del sistema para la landing. Si falla la DB,
    devuelve valores neutros para que la pagina siga renderizando."""
    fallback: dict[str, Any] = {
        "orgs": "-",
        "users": "-",
        "devices": "-",
        "sensors": "-",
        "actuators": "-",
        "templates": "-",
        "farms": "-",
        "zones": "-",
        "templates_rows": [],
        "note": "(DB no disponible)",
    }
    try:
        async with engine.connect() as conn:
            counts: dict[str, int] = {}
            for label, table in [
                ("orgs", "organizations"),
                ("users", "users"),
                ("devices", "devices"),
                ("sensors", "sensors"),
                ("actuators", "actuators"),
                ("templates", "device_templates"),
                ("farms", "farms"),
                ("zones", "zones"),
            ]:
                row = (
                    await conn.execute(text(f"SELECT count(*) FROM {table}"))
                ).first()
                counts[label] = int(row[0]) if row else 0

            tpls = (
                await conn.execute(
                    text(
                        "SELECT display_name, vendor, model_code, device_kind, "
                        "peripherals_json FROM device_templates "
                        "ORDER BY created_at DESC LIMIT 50"
                    )
                )
            ).mappings().all()

            return {
                **{k: str(v) for k, v in counts.items()},
                "templates_rows": [dict(t) for t in tpls],
                "note": "",
            }
    except Exception as exc:
        log.warning("landing_stats_failed", error=str(exc))
        return fallback


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001
    """Setup / teardown del proceso. Llamado por uvicorn una vez."""
    configure_logging()
    log.info(
        "app_startup",
        app_env=settings.app_env,
        log_level=settings.app_log_level,
    )
    settings.assert_production_secrets()

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        log.info("db_connection_ok")
    except Exception as exc:
        log.error("db_connection_failed", error=str(exc))

    if settings.app_env != "test":
        await get_publisher().start()
        await get_subscriber().start()
        register_interval_job(
            expire_stale_commands_job,
            seconds=60,
            job_id="expire_stale_commands",
            kwargs={"ttl_min": COMMAND_TTL_MIN},
        )
        register_interval_job(
            purge_expired_sessions_job,
            seconds=SESSIONS_PURGE_INTERVAL_S,
            job_id="purge_expired_sessions",
        )
        start_scheduler()

    yield

    if settings.app_env != "test":
        stop_scheduler()
        await get_subscriber().stop()
        await get_publisher().stop()

    log.info("app_shutdown")
    await engine.dispose()


def create_app() -> FastAPI:
    """Factory de la app FastAPI. Util para tests."""
    app = FastAPI(
        title="AgroFlow AI Backend",
        version="0.1.0",
        summary="API HTTP/REST + MQTT para la plataforma AgroFlow AI.",
        description=(
            "Backend multi-tenant que expone:\n\n"
            "* **Identity** — JWT, refresh rotation, multi-org.\n"
            "* **Farms + Zones** — CRUD del dominio fisico y dashboard agregado.\n"
            "* **Devices + Templates + Provisioning** — catalogo + claim codes AGR-XXXX-XXXX.\n"
            "* **Telemetry** — persistencia TimescaleDB + continuous aggregates 1m/5m/1h/1d.\n"
            "* **Irrigation** — comandos manuales + reglas (ejecucion en edge).\n"
            "* **Alerts** — engine de reglas + lifecycle ack/resolve/snooze.\n"
            "* **Audit** — bitacora inmutable de toda mutacion.\n\n"
            "Auth: enviar `Authorization: Bearer <accessToken>` (JWT 15 min). "
            "El refresh token (30 dias) se obtiene en `/v1/auth/login` o `/v1/auth/register`."
        ),
        contact={
            "name": "AgroFlow AI",
            "url": "https://agroflow-api.fly.dev",
        },
        license_info={"name": "Proprietary"},
        openapi_tags=[
            {"name": "auth", "description": "Login, refresh, logout, register, password reset."},
            {"name": "me", "description": "Perfil del usuario actual del JWT."},
            {"name": "farms", "description": "Fincas (tenant del agricultor)."},
            {"name": "zones", "description": "Parcelas dentro de una finca; incluye dashboard agregado."},
            {"name": "devices", "description": "Hardware registrado: Pi, MCU, gateways, camaras."},
            {"name": "device-templates", "description": "Plantillas reutilizables para acelerar registro."},
            {"name": "provisioning", "description": "Codigos AGR-XXXX-XXXX para claim por QR."},
            {"name": "actuators", "description": "Valvulas, bombas, luces; estado actual + comandos."},
            {"name": "commands", "description": "Lifecycle queued -> dispatched -> ack/failed/expired/cancelled."},
            {"name": "alert-rules", "description": "Reglas de alerta evaluadas en servidor."},
            {"name": "irrigation-rules", "description": "Reglas de riego automatico (ejecutadas en edge)."},
            {"name": "alerts", "description": "Alertas detectadas: ack, resolve, reopen, snooze."},
            {"name": "audit", "description": "Bitacora inmutable de toda mutacion."},
            {"name": "telemetry", "description": "Historico y ultima lectura por sensor/zona."},
        ],
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["x-request-id"],
        )

    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    register_error_handlers(app)

    app.include_router(auth_router)
    app.include_router(me_router)
    app.include_router(farms_router)
    app.include_router(zones_nested_router)
    app.include_router(zones_router)
    app.include_router(templates_router)
    app.include_router(devices_router)
    app.include_router(devices_claim_router)
    app.include_router(provisioning_router)
    app.include_router(actuators_nested_router)
    app.include_router(actuators_router)
    app.include_router(commands_router)
    app.include_router(alert_rules_nested_router)
    app.include_router(alert_rules_router)
    app.include_router(irrigation_rules_nested_router)
    app.include_router(irrigation_rules_router)
    app.include_router(alerts_router)
    app.include_router(audit_router)
    app.include_router(telemetry_router)
    app.include_router(metrics_router)

    # ---- Landing page ------------------------------------------------------
    @app.get("/", include_in_schema=False, response_class=HTMLResponse)
    async def landing() -> HTMLResponse:
        """Landing publica con stats agregadas y catalogo de hardware."""
        badge_color = {
            "prod": "#2ea043",
            "staging": "#d29922",
            "test": "#a371f7",
            "local": "#58a6ff",
        }.get(settings.app_env, "#8b949e")

        stats = await _gather_landing_stats()
        templates_table_html = _format_templates_table(stats["templates_rows"])

        html = _LANDING_HTML.format(
            env=settings.app_env,
            log_level=settings.app_log_level,
            version="0.1.0",
            badge_color=badge_color,
            stats_note=(
                f'<span style="color:var(--text-dim);font-size:13px;font-weight:400">'
                f'{html_lib.escape(stats["note"])}</span>'
                if stats["note"]
                else ""
            ),
            stat_orgs=stats["orgs"],
            stat_users=stats["users"],
            stat_devices=stats["devices"],
            stat_sensors=stats["sensors"],
            stat_actuators=stats["actuators"],
            stat_templates=stats["templates"],
            stat_farms=stats["farms"],
            stat_zones=stats["zones"],
            templates_table=templates_table_html,
        )
        return HTMLResponse(content=html, status_code=200)

    # ---- /health ------------------------------------------------------------
    @app.get("/health", tags=["health"], include_in_schema=False)
    async def health() -> dict[str, str | bool]:
        """Health check. Verifica conexion a DB con un `SELECT 1`."""
        db_ok = False
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "env": settings.app_env,
            "version": "0.1.0",
        }

    return app


app = create_app()


__all__ = ["app", "create_app", "lifespan"]
