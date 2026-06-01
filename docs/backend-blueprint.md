# AgroFlow AI — Backend Blueprint

> Documento autocontenido para construir el **backend de AgroFlow AI desde
> cero en un repositorio Git separado** (sugerido: `agroflow-backend`).
>
> El backend es la pieza servidor del sistema: expone HTTP/REST a la app
> móvil, se suscribe a MQTT para telemetría en tiempo real, persiste a
> PostgreSQL + TimescaleDB, y publica comandos hacia los dispositivos
> edge (Raspberry Pi). Este documento contiene **todo el contexto
> arquitectónico, modelo de datos, contratos, decisiones, setup y
> roadmap** necesarios para arrancar sin depender del repo de la app
> móvil ni del `deep-research-report.md`.
>
> Este blueprint asume que la app móvil (Expo / React Native) y los
> nodos edge (Raspberry Pi) son consumidores del backend, no parte de
> este repo.

---

## Tabla de contenido

1. [Contexto del producto](#1-contexto-del-producto)
2. [Restricciones duras y criterio de diseño](#2-restricciones-duras-y-criterio-de-diseño)
3. [Arquitectura general (lado servidor)](#3-arquitectura-general-lado-servidor)
4. [Stack tecnológico del backend](#4-stack-tecnológico-del-backend)
5. [Estructura del repositorio backend](#5-estructura-del-repositorio-backend)
6. [Módulos del backend](#6-módulos-del-backend)
7. [Modelo de datos (PostgreSQL + TimescaleDB)](#7-modelo-de-datos-postgresql--timescaledb)
8. [Contratos REST](#8-contratos-rest)
9. [Contratos MQTT (topics, QoS, payloads)](#9-contratos-mqtt-topics-qos-payloads)
10. [Autenticación y autorización](#10-autenticación-y-autorización)
11. [Reglas de riego y alertas](#11-reglas-de-riego-y-alertas)
12. [Auditoría y trazabilidad](#12-auditoría-y-trazabilidad)
13. [Docker Compose y variables de entorno](#13-docker-compose-y-variables-de-entorno)
14. [Plan de arranque paso a paso](#14-plan-de-arranque-paso-a-paso)
15. [Estrategia de testing](#15-estrategia-de-testing)
16. [Observabilidad, logging y métricas](#16-observabilidad-logging-y-métricas)
17. [Seguridad en producción](#17-seguridad-en-producción)
18. [Despliegue (local → VPS)](#18-despliegue-local--vps)
19. [Integración con la app móvil y con los edge devices](#19-integración-con-la-app-móvil-y-con-los-edge-devices)
20. [Convenciones de código y de Git](#20-convenciones-de-código-y-de-git)
21. [Dependencias, licencias y viabilidad comercial](#21-dependencias-licencias-y-viabilidad-comercial)
22. [Roadmap por fases](#22-roadmap-por-fases)
23. [TODOs y preguntas abiertas](#23-todos-y-preguntas-abiertas)
24. [Glosario rápido](#24-glosario-rápido)

---

## 1. Contexto del producto

**AgroFlow AI** es una plataforma de monitoreo y control IoT para
cultivos. El sistema completo se compone de tres planos:

- **Edge (Raspberry Pi 4):** lee sensores (humedad de suelo, pH,
  iluminación, temperatura/humedad ambiente, temperatura de suelo, ADC,
  cámara IA), publica telemetría a MQTT y reacciona a comandos. Puede
  ejecutar reglas locales offline-first.
- **Servidor (este repo):** broker MQTT + base de datos + API HTTP/REST
  + suscriptor MQTT que persiste telemetría + procesador de reglas y
  alertas.
- **App móvil (Expo / React Native):** se conecta directo al broker
  MQTT por WebSocket para vivo, y al backend por HTTP/REST para login,
  dominio (fincas, zonas, usuarios), histórico, reglas y comandos.

La pieza central de la comunicación es **MQTT** porque entrega mensajes
push en milisegundos sobre conexiones TCP persistentes, frente a 50–200
ms de overhead típico de HTTP. El backend **no es el camino crítico**
para telemetría en vivo — la app la recibe directamente del broker. El
backend sí es el camino crítico para CRUD de dominio, autenticación,
histórico, reglas, comandos auditados y alertas.

### Qué resuelve el backend específicamente

- Identidad y multi-tenant (organizaciones, usuarios, roles, sesiones).
- Inventario lógico (fincas, zonas, dispositivos, sensores, actuadores).
- Persistencia de telemetría a TimescaleDB (vía suscriptor MQTT).
- Histórico, agregados y series temporales para dashboards.
- Reglas de riego y de alertas evaluadas en servidor.
- Comandos de actuación (manuales y automáticos) **auditados**.
- Alertas con ack y trazabilidad.
- (v1) Soporte de video: registro de assets, control de sesiones HLS.
- (v1) Notificaciones push.

### Qué NO resuelve el backend

- Lazos de control duros en sensor/actuador (eso vive en la Pi/MCU).
- Inferencia de cámara IA en tiempo real (vive en la Pi).
- Renderizado de UI (vive en la app).
- Reglas que deben funcionar **sin Internet** (viven en el edge).

---

## 2. Restricciones duras y criterio de diseño

Tres restricciones definen toda la arquitectura:

1. **Latencia mínima sensor → app.** MQTT es obligatorio. El backend
   debe procesar telemetría en background sin bloquear el camino vivo
   sensor → broker → app.
2. **Despliegue diferido.** Por ahora todo corre con Docker Compose en
   máquina local. Cuando se decida desplegar, **el mismo
   `docker-compose.yml` se va a un VPS sin reescribir nada.** Esto
   condiciona cómo se exponen puertos, cómo se manejan secretos y cómo
   se configuran los servicios entre sí.
3. **Compatibilidad total con Raspberry Pi 4 + sensores estándar.** El
   contrato MQTT y los esquemas de datos deben ser razonables para
   código Python en la Pi (`paho-mqtt`,
   `adafruit-circuitpython-*`).

Criterio adicional asumido:

- **Offline-first en el edge.** El backend no es punto único de fallo
  para riego. Las reglas críticas viven en la Pi. El backend es la
  fuente de verdad histórica y de configuración.
- **Multi-tenant desde día 1** (`org_id` en cada tabla y en cada topic
  MQTT). Migrar a multi-tenant después es muy doloroso.
- **Tipado fuerte y validación de DTOs** en todos los bordes (Pydantic).
- **Sin lock-in.** Stack 100% open source comercialmente apto. JWT
  propio; Supabase solo se considera como alternativa de aceleración
  para Auth si urge (ver §10).

---

## 3. Arquitectura general (lado servidor)

### 3.1 Diagrama de componentes

```mermaid
flowchart LR
    subgraph EDGE[Edge - Raspberry Pi]
      SENS[Sensores I2C/UART/SPI/GPIO]
      PI[Python + paho-mqtt]
      SENS --> PI
    end

    subgraph SERVER[Servidor - docker compose]
      BROKER[Mosquitto<br/>MQTT 1883 + WS 9001]
      API[FastAPI<br/>HTTP REST + WS opcional<br/>Suscriptor MQTT]
      DB[(PostgreSQL 16<br/>+ TimescaleDB)]
      MEDIA[MediaMTX<br/>HLS/WebRTC<br/>opcional v1]
    end

    APP[App Expo / React Native]

    PI -- publish reading/state/heartbeat --> BROKER
    BROKER -- subscribe --> API
    API -- INSERT --> DB
    API -- SELECT --> DB
    API -- publish command/config --> BROKER
    BROKER -- subscribe command --> PI
    BROKER -- WebSocket telemetry vivo --> APP
    APP -- HTTPS REST (auth, CRUD, histórico) --> API
    APP -- HLS opcional --> MEDIA
```

Lo importante: el broker hace **fan-out simultáneo** a backend y app.
El backend persiste en background sin estar en el camino crítico de la
app. La app pinta inmediato.

### 3.2 Roles del backend

- **API HTTP/REST** (FastAPI/uvicorn): login, refresh, CRUD de dominio,
  histórico, comandos, reglas, alertas, auditoría.
- **Suscriptor MQTT** (worker dentro del mismo proceso o separado): se
  conecta a Mosquitto al startup, se suscribe a topics de telemetría,
  estado y heartbeat, y persiste a TimescaleDB.
- **Publicador MQTT** (mismo cliente): cuando la API recibe un comando,
  lo publica a `agroflow/<org>/<field>/<zone>/<actuator>/command`.
- **Procesador de reglas** (worker async): evalúa reglas de riego y
  alertas a partir de telemetría persistida o en streaming.
- **Procesador de alertas:** detecta umbrales, anomalías y push.

### 3.3 Modelo de despliegue

Todo el lado servidor se levanta con un único `docker compose up -d`.
Local hoy, VPS mañana — el mismo archivo. Servicios:

- `mosquitto` — broker MQTT (1883 TCP, 9001 WebSocket).
- `timescaledb` — Postgres 16 + extensión TimescaleDB.
- `api` — FastAPI + uvicorn.
- `pgadmin` (opcional, dev) — admin web de Postgres.
- (v1) `mediamtx` — streaming HLS/WebRTC.
- (v1) `caddy` o `traefik` — TLS y reverse proxy en producción.

---

## 4. Stack tecnológico del backend

| Componente | Tecnología | Versión sugerida | Licencia | Por qué |
|---|---|---|---|---|
| Lenguaje | **Python** | 3.11+ | PSF | Mismo lenguaje que la Pi. |
| Framework HTTP | **FastAPI** | 0.110+ | MIT | Async nativo, OpenAPI gratis, Pydantic. |
| Servidor ASGI | **uvicorn** | 0.29+ | BSD | Rápido, simple. Detrás de Caddy/Traefik en prod. |
| Validación / DTOs | **Pydantic v2** | 2.x | MIT | Viene con FastAPI. |
| ORM | **SQLAlchemy 2.x async** o **SQLModel** | 2.0+ | MIT | Async, tipado. SQLModel si quieres Pydantic + ORM en una sola clase. |
| Driver Postgres | **asyncpg** | 0.29+ | Apache 2.0 | Driver async más rápido. |
| Migraciones | **Alembic** | 1.13+ | MIT | Versiona el esquema en el repo. |
| Cliente MQTT | **paho-mqtt** | 2.x | EPL/EDL | Cliente oficial Eclipse, también en la Pi. |
| Cliente MQTT async (alt) | **asyncio-mqtt** / **aiomqtt** | última | BSD | Wrap async de paho. |
| Auth / JWT | **python-jose** + **passlib[bcrypt]** | última | MIT | Firma y verificación de JWT, hashing de passwords. |
| Tareas en background | **FastAPI BackgroundTasks** + workers async propios | — | — | MVP sin Celery. |
| Logging | **structlog** o `logging` estándar con JSON | última | MIT/Apache | Logs estructurados desde día 1. |
| Métricas | **prometheus-client** | última | Apache 2.0 | `/metrics` endpoint. |
| Testing | **pytest**, **pytest-asyncio**, **httpx**, **pytest-postgresql** o testcontainers | última | MIT | Stack estándar. |
| Linter / formatter | **ruff** + **black** + **mypy** | última | MIT | Calidad de código. |
| Manejo de deps | **uv** (recomendado) o **poetry** | última | Apache/MIT | uv es muy rápido y reciente. |
| Imagen base | `python:3.11-slim` | — | PSF | Slim para tamaño. |
| DB | **PostgreSQL 16 + TimescaleDB** | `timescale/timescaledb:latest-pg16` | PostgreSQL + Apache 2.0 + TSL | Hypertables, retention, compression. |
| Broker | **Mosquitto** | `eclipse-mosquitto:2` | EPL/EDL | TLS, ACLs, listeners WS. |

Dependencias mínimas en `pyproject.toml`:

```toml
[project]
name = "agroflow-backend"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "fastapi>=0.110",
    "uvicorn[standard]>=0.29",
    "pydantic>=2.6",
    "pydantic-settings>=2.2",
    "sqlalchemy[asyncio]>=2.0",
    "asyncpg>=0.29",
    "alembic>=1.13",
    "paho-mqtt>=2.0",
    "python-jose[cryptography]>=3.3",
    "passlib[bcrypt]>=1.7",
    "structlog>=24.1",
    "prometheus-client>=0.20",
    "httpx>=0.27",
]

[project.optional-dependencies]
dev = [
    "pytest>=8",
    "pytest-asyncio>=0.23",
    "pytest-cov>=5",
    "ruff>=0.4",
    "black>=24.3",
    "mypy>=1.9",
    "testcontainers[postgres]>=4.0",
]
```

---

## 5. Estructura del repositorio backend

Sugerencia de layout (monolito modular, **no** microservicios). El
objetivo es separar dominio, infraestructura y aplicación de forma
clara para poder extraer módulos a servicios independientes el día que
sea necesario.

```
agroflow-backend/
├── README.md                       # cómo correr/instalar/configurar
├── backend-blueprint.md            # este documento (referencia técnica)
├── pyproject.toml
├── uv.lock                         # o poetry.lock
├── Dockerfile
├── docker-compose.yml              # mosquitto + timescale + api (+ pgadmin)
├── .env.example                    # plantilla, sin secretos reales
├── .gitignore
├── .dockerignore
├── alembic.ini
├── alembic/
│   ├── env.py
│   └── versions/                   # migraciones versionadas
├── infra/
│   ├── mosquitto/
│   │   ├── mosquitto.conf
│   │   ├── acl                     # ACLs por dispositivo
│   │   └── passwords               # generado con mosquitto_passwd
│   └── caddy/                      # (v1) TLS y reverse proxy
│       └── Caddyfile
├── scripts/
│   ├── bootstrap.sh                # primer arranque, crea hypertable
│   ├── seed_dev.py                 # datos demo para desarrollo
│   └── publish_fake_telemetry.py   # simula la Pi
├── src/agroflow/
│   ├── __init__.py
│   ├── main.py                     # entrypoint FastAPI + lifespan
│   ├── config.py                   # Settings (pydantic-settings)
│   ├── logging_setup.py
│   ├── deps.py                     # dependencias FastAPI compartidas
│   ├── core/
│   │   ├── db.py                   # engine async, sessionmaker
│   │   ├── security.py             # JWT, hashing, OAuth2 schemes
│   │   ├── mqtt_client.py          # cliente compartido publicador
│   │   ├── errors.py               # excepciones del dominio + handler
│   │   ├── pagination.py
│   │   └── time.py                 # utilidades de tiempo (UTC)
│   ├── modules/
│   │   ├── identity/
│   │   │   ├── models.py           # ORM: User, Org, Role, Session
│   │   │   ├── schemas.py          # Pydantic DTOs
│   │   │   ├── service.py          # casos de uso
│   │   │   ├── repository.py       # acceso a DB
│   │   │   └── router.py           # endpoints /v1/auth, /v1/me
│   │   ├── devices/
│   │   │   ├── models.py           # Device, Sensor, Actuator
│   │   │   ├── schemas.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── router.py           # /v1/devices, /v1/sensors, /v1/actuators
│   │   ├── farms/                  # organizations / fields / zones
│   │   │   ├── models.py
│   │   │   ├── schemas.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── router.py           # /v1/orgs, /v1/fields, /v1/zones
│   │   ├── telemetry/
│   │   │   ├── models.py           # TelemetryReading hypertable
│   │   │   ├── schemas.py
│   │   │   ├── repository.py
│   │   │   ├── subscriber.py       # worker MQTT que persiste
│   │   │   ├── aggregates.py       # consultas de histórico
│   │   │   └── router.py           # /v1/telemetry/history
│   │   ├── irrigation/
│   │   │   ├── models.py           # Rule, RuleExecution, Command
│   │   │   ├── schemas.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   ├── engine.py           # evaluador de reglas
│   │   │   └── router.py           # /v1/rules, /v1/commands
│   │   ├── alerts/
│   │   │   ├── models.py
│   │   │   ├── schemas.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   ├── detector.py         # umbrales y anomalías
│   │   │   └── router.py           # /v1/alerts
│   │   ├── media/                  # v1, opcional
│   │   │   ├── models.py
│   │   │   ├── schemas.py
│   │   │   └── router.py
│   │   └── audit/
│   │       ├── models.py
│   │       ├── schemas.py
│   │       ├── repository.py
│   │       ├── service.py          # audit() helper
│   │       └── router.py           # /v1/audit
│   ├── workers/
│   │   ├── mqtt_subscriber.py      # arranca telemetry.subscriber
│   │   └── rules_engine.py         # arranca evaluador de reglas
│   └── api/
│       ├── v1.py                   # APIRouter principal v1
│       └── health.py               # /health, /ready, /metrics
└── tests/
    ├── conftest.py
    ├── unit/
    │   ├── identity/
    │   ├── irrigation/
    │   └── ...
    ├── integration/
    │   ├── api/                    # pruebas de endpoints HTTP
    │   ├── mqtt/                   # publica → ve fila en DB
    │   └── ...
    └── e2e/                        # opcional, con Pi simulada
```

Reglas de organización:

- **Cada módulo es autocontenido** (`models.py`, `schemas.py`,
  `service.py`, `repository.py`, `router.py`). Si un módulo necesita
  algo de otro, lo importa explícitamente.
- **`core/` no importa de `modules/`.** Solo al revés.
- **`router.py` no toca DB directamente,** habla con `service.py`.
- **`service.py` orquesta `repository.py` y publica MQTT.**
- **`repository.py` solo SQL/ORM.**

---

## 6. Módulos del backend

### 6.1 `identity`

Responsabilidad: usuarios, organizaciones, roles, sesiones, JWT.

Entidades: `Organization`, `User`, `Role`, `Session` (refresh tokens).

Endpoints clave (ver §8 para detalle):
- `POST /v1/auth/login`
- `POST /v1/auth/refresh`
- `POST /v1/auth/logout`
- `GET /v1/me`
- `POST /v1/orgs` (admin)
- `POST /v1/users` (admin)

Notas:
- Hash de password con bcrypt (12 rounds en prod).
- JWT firmado con HS256 (MVP) o RS256 (cuando haya rotación).
- Tokens de acceso 15 min, refresh 30 días.
- Multi-tenant: cada usuario pertenece a una org; cada request resuelve
  `org_id` desde el JWT para filtrar todas las queries.

### 6.2 `farms`

Responsabilidad: dominio físico — fincas (`fields`) y zonas (`zones`).

Entidades: `Field`, `Zone`. Multi-tenant por `org_id`.

Endpoints:
- `GET/POST/PATCH/DELETE /v1/fields`
- `GET/POST/PATCH/DELETE /v1/fields/{field_id}/zones`
- `GET /v1/zones/{id}/dashboard` (delega a `telemetry`)

### 6.3 `devices`

Responsabilidad: inventario de hardware — Pis, MCUs, cámaras, sensores
y actuadores. Heartbeat. Registro seguro y emisión de credenciales MQTT.

Entidades: `Device`, `Sensor`, `Actuator`.

Endpoints:
- `POST /v1/devices/register` — alta segura (token de provisión); el
  servidor genera credenciales MQTT (usuario y password por dispositivo),
  las inserta en `mosquitto/passwords` y `mosquitto/acl` (vía
  recarga del broker), y devuelve credenciales al dispositivo. **No
  vuelve a devolverlas después.**
- `GET /v1/devices`
- `PATCH /v1/devices/{id}` (rename, asignar a zona)
- `POST /v1/devices/{id}/rotate-credentials`
- `POST /v1/devices/{id}/sensors` — declara qué sensores tiene
- `POST /v1/devices/{id}/actuators`

Heartbeat: el suscriptor MQTT recibe `agroflow/<org>/<device>/heartbeat`
y actualiza `devices.last_seen_at`.

### 6.4 `telemetry`

Responsabilidad: persistir lecturas de sensores que llegan por MQTT y
servir histórico.

Componentes:
- `subscriber.py` — worker async que se conecta a Mosquitto al startup
  vía lifespan de FastAPI, se suscribe a
  `agroflow/+/+/+/+/reading`, y persiste cada mensaje.
- `aggregates.py` — consultas optimizadas con TimescaleDB
  (`time_bucket`, continuous aggregates).
- `router.py` — endpoints de histórico.

Endpoints:
- `GET /v1/telemetry/history?zone_id=...&from=...&to=...&bucket=1m`
- `GET /v1/zones/{id}/dashboard` — agregado para pantalla principal.

### 6.5 `irrigation`

Responsabilidad: reglas de riego y comandos auditados a actuadores.

Entidades: `Rule`, `RuleExecution`, `Command`.

Componentes:
- `engine.py` — evaluador async que reacciona a telemetría/eventos.
  En MVP, polling cada 30 s; en v1, suscripción MQTT.
- `service.py` — `run_command()` registra `Command`, publica a MQTT
  (QoS 1), espera ack vía suscripción al topic `state` y actualiza
  status del comando.

Endpoints:
- `POST /v1/rules/irrigation`
- `GET/PATCH/DELETE /v1/rules/{id}`
- `POST /v1/commands/irrigation/run` — riego manual.
- `GET /v1/commands?zone_id=...`

### 6.6 `alerts`

Responsabilidad: detectar condiciones de alerta, enviar push, gestionar
ack y escalado.

Entidades: `Alert`, `AlertRule` (puede ser parte de `Rule` con `kind`).

Componentes:
- `detector.py` — evalúa umbrales sobre telemetría reciente.

Endpoints:
- `GET /v1/alerts?status=open&severity=high`
- `POST /v1/alerts/{id}/ack`
- `POST /v1/alerts/{id}/resolve`

### 6.7 `media` (v1)

Responsabilidad: registro de assets y control de sesiones HLS/WebRTC
contra MediaMTX. En MVP, no se implementa.

### 6.8 `audit`

Responsabilidad: bitácora inmutable de acciones (login, comando,
cambio de regla, etc.).

Helper `audit(actor, entity, action, payload)` que cualquier servicio
puede llamar tras una operación con efecto.

Endpoint: `GET /v1/audit?...` con filtros y paginación.

---

## 7. Modelo de datos (PostgreSQL + TimescaleDB)

### 7.1 Tablas principales

| Tabla | Campos principales | Índices | Notas |
|---|---|---|---|
| `organizations` | `id (uuid pk), name, timezone, created_at` | `unique(name)` | Multi-tenant |
| `users` | `id (uuid pk), org_id fk, email unique, password_hash, role, status, created_at` | `org_id`, `email` | bcrypt en `password_hash` |
| `sessions` | `id (uuid pk), user_id fk, refresh_token_hash, expires_at, revoked_at, user_agent, ip` | `user_id, expires_at` | Refresh tokens |
| `fields` | `id (uuid pk), org_id fk, name, location_geo (point), area_m2, created_at` | `org_id` | Finca |
| `zones` | `id (uuid pk), field_id fk, name, crop_type, area_m2, created_at` | `field_id` | Unidad de control |
| `devices` | `id (uuid pk), org_id fk, serial unique, type (pi\|mcu\|camera\|gateway), firmware, mqtt_username unique, last_seen_at, status` | `org_id, serial` | Inventario hardware |
| `sensors` | `id (uuid pk), device_id fk, zone_id fk nullable, sensor_type, unit, calibration_json, created_at` | `device_id, zone_id, sensor_type` | Inventario lógico |
| `actuators` | `id (uuid pk), device_id fk, zone_id fk nullable, actuator_type, channel, current_state, updated_at` | `device_id, zone_id` | Bomba/válvula/luz |
| `telemetry_readings` | `ts timestamptz, sensor_id fk, zone_id fk, value_num double precision, value_json jsonb, quality_flag smallint` | **hypertable por `ts`**; `(zone_id, ts desc)`, `(sensor_id, ts desc)` | **TimescaleDB** |
| `rules` | `id (uuid pk), zone_id fk, kind (irrigation\|alert), enabled, priority, spec_json jsonb, created_at, updated_at` | `zone_id, enabled, kind` | Spec libre validada en API |
| `rule_executions` | `id (uuid pk), rule_id fk, started_at, ended_at, result, reason, payload_json` | `rule_id, started_at desc` | Evidencia |
| `commands` | `id (uuid pk), zone_id fk, actuator_id fk, actor_user_id fk nullable, source (manual\|rule\|edge), action, payload_json, requested_at, dispatched_at, ack_at, status` | `zone_id, requested_at desc, status` | Trazabilidad |
| `alerts` | `id (uuid pk), zone_id fk, severity (low\|med\|high\|critical), category, message, payload_json, created_at, ack_at, ack_by, resolved_at, resolved_by` | `zone_id, created_at desc, severity, ack_at` | Operación |
| `media_assets` | `id (uuid pk), camera_device_id fk, kind, path, started_at, duration_s, metadata_json` | `camera_device_id, started_at desc` | v1 |
| `audit_log` | `id (uuid pk), org_id fk, actor_type (user\|device\|system), actor_id, entity, entity_id, action, ts, payload_json, ip, user_agent` | `org_id, ts desc, entity` | Trazabilidad |

### 7.2 Hypertable y políticas TimescaleDB

```sql
-- 1) Crear hypertable
SELECT create_hypertable(
    'telemetry_readings',
    'ts',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists => TRUE
);

-- 2) Compresión (después de N días)
ALTER TABLE telemetry_readings SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'sensor_id, zone_id',
    timescaledb.compress_orderby = 'ts DESC'
);
SELECT add_compression_policy('telemetry_readings', INTERVAL '7 days');

-- 3) Retención (borra raw después de N días)
SELECT add_retention_policy('telemetry_readings', INTERVAL '90 days');

-- 4) Continuous aggregate por minuto/hora/día (ejemplo)
CREATE MATERIALIZED VIEW telemetry_readings_1m
WITH (timescaledb.continuous) AS
SELECT
    sensor_id,
    zone_id,
    time_bucket('1 minute', ts) AS bucket,
    avg(value_num) AS avg_value,
    min(value_num) AS min_value,
    max(value_num) AS max_value,
    count(*)       AS n
FROM telemetry_readings
GROUP BY sensor_id, zone_id, bucket
WITH NO DATA;

SELECT add_continuous_aggregate_policy(
    'telemetry_readings_1m',
    start_offset => INTERVAL '1 day',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute'
);
```

Las migraciones Alembic deben crear la tabla **antes** de invocar
`create_hypertable`. Recomendación: crear la tabla en una migración
estándar y luego un `op.execute(...)` con el `SELECT
create_hypertable(...)`.

### 7.3 Reglas de integridad y soft-delete

- **UUID v7** o v4 como PKs (no autoincrement) para evitar exponer
  conteos y para que los IDs sean únicos cross-instancia.
- **`org_id` en todas las tablas con datos del cliente** (devices,
  fields, zones, telemetry indirecto via zone…). Cada query del API
  filtra siempre por `org_id` resuelto del JWT — **no confiar nunca en
  un `org_id` que venga del cliente**.
- **Soft-delete** opcional por `deleted_at` en entidades de dominio
  (orgs, fields, zones, rules). Telemetría no se borra lógicamente.
- **Foreign keys con `ON DELETE`** explícito (`RESTRICT` por defecto;
  `CASCADE` solo donde tiene sentido — p.ej. `field` borrado borra
  `zones`).

---

## 8. Contratos REST

### 8.1 Convenciones generales

- **Versionado en URL:** `/v1/...`. Cambios incompatibles bumpean a
  `/v2`.
- **JSON** en todas las requests/responses.
- **Auth:** `Authorization: Bearer <jwt>` excepto `/v1/auth/login` y
  `/v1/auth/refresh` y `/health`.
- **Paginación:** `?limit=` (max 200, default 50) y `?cursor=` opaco
  (no offset). Respuesta incluye `next_cursor`.
- **Filtros temporales:** ISO 8601 UTC (`?from=2026-05-01T00:00:00Z`).
- **Errores:** RFC 7807 (problem+json) o forma simplificada
  `{ "error": { "code": "...", "message": "...", "details": {...} } }`.
  Códigos consistentes: `auth.invalid_credentials`,
  `validation.field_required`, `not_found`, `forbidden`, `conflict`,
  `rate_limited`, `internal`.
- **Idempotencia:** endpoints que disparan acciones (comandos)
  aceptan `Idempotency-Key` header.
- **CORS:** habilitado solo para los orígenes de la app (Expo dev URL,
  dominio de producción). Configurable por env.
- **Rate limit:** mínimo en `/v1/auth/login` (ej. 5 intentos / 5 min).

### 8.2 Endpoints

#### Auth e identidad

| Método | Path | Body | Respuesta | Notas |
|---|---|---|---|---|
| POST | `/v1/auth/login` | `{email, password}` | `{access_token, refresh_token, user}` | JWT 15 min, refresh 30 días |
| POST | `/v1/auth/refresh` | `{refresh_token}` | `{access_token, refresh_token}` | Rota refresh |
| POST | `/v1/auth/logout` | `{refresh_token?}` | `204` | Revoca sesión |
| GET  | `/v1/me` | — | `{id, email, role, org}` | Perfil |
| PATCH | `/v1/me` | parcial | `user` | |

#### Organización, fincas, zonas

| Método | Path | Notas |
|---|---|---|
| GET/POST | `/v1/orgs` | Solo admin global |
| GET/POST/PATCH/DELETE | `/v1/fields` | CRUD finca |
| GET/POST/PATCH/DELETE | `/v1/fields/{field_id}/zones` | CRUD zona |
| GET | `/v1/zones/{id}/dashboard` | Agregado para pantalla principal: últimas lecturas, estado actuadores, alertas abiertas, últimas ejecuciones de regla |

#### Dispositivos / sensores / actuadores

| Método | Path | Notas |
|---|---|---|
| POST | `/v1/devices/register` | Alta con token de provisión, devuelve credenciales MQTT |
| GET/PATCH | `/v1/devices/{id}` | |
| POST | `/v1/devices/{id}/rotate-credentials` | |
| POST | `/v1/devices/{id}/sensors` | Declara sensor |
| POST | `/v1/devices/{id}/actuators` | Declara actuador |
| GET | `/v1/sensors`, `/v1/actuators` | List por org/field/zone |

#### Telemetría

| Método | Path | Notas |
|---|---|---|
| GET | `/v1/telemetry/history` | Params: `zone_id`, `sensor_id?`, `from`, `to`, `bucket=raw\|1m\|5m\|1h\|1d` |

#### Reglas y comandos

| Método | Path | Notas |
|---|---|---|
| POST | `/v1/rules/irrigation` | Crea regla |
| GET/PATCH/DELETE | `/v1/rules/{id}` | |
| POST | `/v1/commands/irrigation/run` | Body: `{zone_id, actuator_id, action: "on"\|"off"\|"pulse", duration_s?}`. Publica a MQTT y devuelve `command_id`. |
| GET | `/v1/commands` | Listado con filtros y status |

#### Alertas

| Método | Path | Notas |
|---|---|---|
| GET | `/v1/alerts` | Filtros |
| POST | `/v1/alerts/{id}/ack` | |
| POST | `/v1/alerts/{id}/resolve` | |

#### Auditoría

| Método | Path | Notas |
|---|---|---|
| GET | `/v1/audit` | Filtros: `entity`, `actor_id`, `from`, `to` |

#### Salud y métricas

| Método | Path | Notas |
|---|---|---|
| GET | `/health` | Liveness, sin auth, devuelve `200 OK` |
| GET | `/ready` | Readiness: chequea DB y broker |
| GET | `/metrics` | Prometheus, autenticado o restringido por red |

### 8.3 Ejemplo de DTOs (Pydantic)

```python
class TelemetryHistoryParams(BaseModel):
    zone_id: UUID
    sensor_id: UUID | None = None
    from_: datetime = Field(alias="from")
    to: datetime
    bucket: Literal["raw", "1m", "5m", "1h", "1d"] = "raw"

class TelemetryPoint(BaseModel):
    ts: datetime
    value: float
    quality: int = 0

class TelemetryHistoryResponse(BaseModel):
    sensor_id: UUID
    zone_id: UUID
    unit: str
    points: list[TelemetryPoint]

class IrrigationCommandIn(BaseModel):
    zone_id: UUID
    actuator_id: UUID
    action: Literal["on", "off", "pulse"]
    duration_s: int | None = Field(None, ge=1, le=3600)

class IrrigationCommandOut(BaseModel):
    command_id: UUID
    status: Literal["queued", "dispatched", "ack", "failed"]
    requested_at: datetime
```

---

## 9. Contratos MQTT (topics, QoS, payloads)

### 9.1 Jerarquía de topics

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/state
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/command
agroflow/<orgId>/<deviceId>/heartbeat
agroflow/<orgId>/<deviceId>/log
agroflow/<orgId>/<fieldId>/<zoneId>/alert            # eventos urgentes
```

Reglas:
- **`orgId` siempre presente.** Habilita ACLs multi-tenant en Mosquitto.
- **Sin caracteres raros.** Solo `[a-z0-9-]`. Los IDs son UUIDs sin
  guiones (32 chars hex) o con guiones — definir y respetar.
- **Una jerarquía estable.** Cambiarla rompe a todos los clientes.

### 9.2 QoS y retain

| Tipo | Topic | QoS | Retain | Razón |
|---|---|---|---|---|
| Reading | `.../sensor/reading` | 0 | No | Volumen alto; pérdidas ocasionales OK |
| Actuator state | `.../actuator/state` | 1 | **Sí** | Cliente nuevo debe conocer el último estado |
| Actuator command | `.../actuator/command` | 1 | No | Garantía de entrega + audit |
| Heartbeat | `.../device/heartbeat` | 0 | No | Telemetría operativa |
| Log | `.../device/log` | 0 | No | |
| Alert | `.../zone/alert` | 1 | No | Garantía de entrega |

### 9.3 Payloads (JSON mínimo)

```json
// reading
{ "ts": 1715175600, "v": 23.4, "u": "%RH", "q": 0 }

// actuator state
{ "ts": 1715175600, "state": "on", "channel": 0 }

// actuator command
{
  "cmd_id": "0190b2c5-...-...",
  "ts": 1715175600,
  "action": "pulse",
  "duration_s": 120,
  "actor": { "type": "user", "id": "..." }
}

// heartbeat
{ "ts": 1715175600, "uptime_s": 12345, "fw": "1.2.3", "ip": "192.168.1.42" }

// alert
{ "ts": 1715175600, "severity": "high", "category": "ph_out_of_range", "message": "...", "data": {...} }
```

Notas:
- `ts` en epoch seconds UTC. Usar `int` no `float` salvo necesidad real.
- `v` numérico cuando sea posible; `vj` o `value_json` para multi-valor
  (ej. acelerómetro). El backend persiste en `value_num` y/o
  `value_json`.

### 9.4 Mosquitto: configuración mínima

`infra/mosquitto/mosquitto.conf`:

```
listener 1883
protocol mqtt

listener 9001
protocol websockets

# Auth
allow_anonymous false
password_file /mosquitto/config/passwords
acl_file /mosquitto/config/acl

persistence true
persistence_location /mosquitto/data/

log_dest stdout
log_type all
```

`infra/mosquitto/acl` (ejemplo):

```
# Backend: full access
user backend
topic readwrite agroflow/#

# Per-device ACL: only its own org and topics
user dev_<deviceId>
topic write agroflow/<orgId>/+/+/+/reading
topic write agroflow/<orgId>/<deviceId>/heartbeat
topic write agroflow/<orgId>/<deviceId>/log
topic readwrite agroflow/<orgId>/+/+/+/state
topic read agroflow/<orgId>/+/+/+/command

# App users: read-only telemetry; write nothing directly
user app_<userId>
topic read agroflow/<orgId>/#
```

Las ACLs por dispositivo se generan **dinámicamente** desde el backend
cuando `POST /v1/devices/register` crea el device. Recargar Mosquitto
sin downtime con `kill -HUP <pid>`.

---

## 10. Autenticación y autorización

### 10.1 Decisión: JWT propio en FastAPI (recomendado)

Razones:
- Cero dependencias externas, cero costos, cero lock-in.
- Mismo JWT sirve para HTTP REST y para CONNECT MQTT (Mosquitto
  valida vía plugin o vía ACL dinámica con webhook).
- La app ya tiene `expo-secure-store` para guardar tokens.

Flujo:
1. `POST /v1/auth/login` con `email + password`.
2. Backend valida con bcrypt, emite **access token** (JWT, HS256, 15
   min) y **refresh token** (random 256-bit, hash en DB, 30 días).
3. Cliente manda `Authorization: Bearer <access>` en cada request.
4. Cuando expira, llama `POST /v1/auth/refresh` con el refresh token,
   recibe par nuevo (rotación).
5. `POST /v1/auth/logout` revoca refresh.

### 10.2 Claims del JWT

```json
{
  "sub": "<user_id>",
  "org": "<org_id>",
  "role": "owner|admin|operator|viewer",
  "iat": 1715175600,
  "exp": 1715176500,
  "jti": "<uuid>"
}
```

El middleware FastAPI:
- Valida firma y `exp`.
- Carga `current_user` con `org_id` y `role`.
- Inyecta dependency `Depends(require_role("admin"))` en endpoints
  sensibles.

### 10.3 Roles

- **owner** — dueño de la org. Todo.
- **admin** — administra usuarios, dispositivos, reglas.
- **operator** — opera (manda comandos, ack alertas).
- **viewer** — solo lectura.

Matriz de autorización por endpoint en una tabla central
(`core/security.py`).

### 10.4 Auth de dispositivos (Pi)

- El device se registra con un token de provisión generado por un admin.
- Backend genera `mqtt_username` (ej. `dev_<deviceId>`) y
  `mqtt_password` random fuerte, los inserta en `mosquitto/passwords`
  (`mosquitto_passwd -b`) y `mosquitto/acl`, y devuelve credenciales al
  device **una sola vez**.
- El device las guarda localmente (chmod 600) y se conecta al broker.
- Rotación: `POST /v1/devices/{id}/rotate-credentials`.

Alternativa moderna (v1): autenticación MQTT basada en JWT con
**Mosquitto + plugin go-auth** o un **webhook** (`auth_plugin`) que
valida el JWT contra el backend.

### 10.5 Alternativa Supabase Auth (acelerador)

Si urge tener Google Sign-in / magic links / reset de password sin
escribir nada, usar **Supabase solo para Auth**:

- App habla con Supabase para login → recibe JWT firmado por Supabase.
- Backend valida JWT con la pubkey JWKS de Supabase y mapea
  `auth_user_id` → `users.id` de la org.
- Mosquitto valida el mismo JWT.
- Costo: $0 hasta 50k MAU.

Coste: lock-in con Supabase para identidad. **Para MVP, ir con JWT
propio**; Supabase queda como ruta de aceleración si el tiempo aprieta.

---

## 11. Reglas de riego y alertas

### 11.1 Dos niveles de evaluación

1. **Edge (Pi):** reglas críticas que deben funcionar **sin Internet**.
   "Si humedad < umbral por N min y no hay bloqueo, riega máximo X
   min". Esto vive en código de la Pi, no en este repo.
2. **Servidor (este repo):** ventanas horarias, restricciones por
   clima, histéresis, correlación entre sensores, alertas
   enriquecidas. Reacciona a eventos MQTT y persiste.

### 11.2 Modelo de regla

`Rule.spec_json` (validado con Pydantic discriminated unions):

```json
// Riego por humedad
{
  "kind": "irrigation_humidity",
  "sensor_id": "...",
  "actuator_id": "...",
  "humidity_below": 35,
  "min_minutes_below": 5,
  "pulse_duration_s": 120,
  "cooldown_minutes": 30,
  "active_window": { "start": "06:00", "end": "20:00" }
}

// Alerta por umbral
{
  "kind": "alert_threshold",
  "sensor_id": "...",
  "operator": ">=",
  "value": 8.5,
  "min_minutes": 3,
  "severity": "high",
  "message": "pH demasiado alto"
}
```

### 11.3 Engine de reglas

`irrigation/engine.py` y `alerts/detector.py` corren como tasks async
arrancadas en el lifespan de FastAPI. MVP: polling cada 30 s sobre la
última ventana de telemetría. v1: stream-based, suscriptos a eventos
MQTT directamente.

Cada ejecución de regla escribe `RuleExecution` con `result` y
`reason`, y si dispara comando, registra `Command` antes de publicar a
MQTT. El comando queda en estado `queued → dispatched → ack | failed`.

---

## 12. Auditoría y trazabilidad

`audit_log` recibe una entrada por cada acción con efecto:

- Login / logout / refresh.
- Alta/edición/baja de usuario, device, sensor, actuator, regla, zona.
- Comando emitido (con `actor_user_id` o `actor_type=rule`).
- Ack / resolve de alerta.

Campos típicos: `actor_type`, `actor_id`, `entity`, `entity_id`,
`action`, `payload_json` (diff o request), `ts`, `ip`, `user_agent`.

Helper `audit(...)` exportado desde `modules/audit/service.py`. Cada
`service.py` lo invoca después de la operación exitosa.

Política: **inmutable**. La tabla no expone PATCH/DELETE. Cuando un
auditor lo necesite, leer y exportar.

---

## 13. Docker Compose y variables de entorno

### 13.1 `docker-compose.yml` (MVP)

```yaml
services:
  mosquitto:
    image: eclipse-mosquitto:2
    container_name: agroflow_mosquitto
    ports:
      - "1883:1883"
      - "9001:9001"
    volumes:
      - ./infra/mosquitto/mosquitto.conf:/mosquitto/config/mosquitto.conf
      - ./infra/mosquitto/passwords:/mosquitto/config/passwords
      - ./infra/mosquitto/acl:/mosquitto/config/acl
      - mosquitto_data:/mosquitto/data
      - mosquitto_log:/mosquitto/log
    restart: unless-stopped

  timescaledb:
    image: timescale/timescaledb:latest-pg16
    container_name: agroflow_timescale
    environment:
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: ${POSTGRES_DB}
    ports:
      - "5432:5432"
    volumes:
      - tsdb_data:/var/lib/postgresql/data
    restart: unless-stopped

  api:
    build: .
    container_name: agroflow_api
    env_file: .env
    depends_on:
      - mosquitto
      - timescaledb
    ports:
      - "8000:8000"
    restart: unless-stopped
    command: >
      uvicorn agroflow.main:app
      --host 0.0.0.0 --port 8000 --workers 2

  pgadmin:
    image: dpage/pgadmin4:latest
    container_name: agroflow_pgadmin
    environment:
      PGADMIN_DEFAULT_EMAIL: ${PGADMIN_EMAIL:-admin@local}
      PGADMIN_DEFAULT_PASSWORD: ${PGADMIN_PASSWORD:-admin}
    ports:
      - "5050:80"
    profiles: ["dev"]

volumes:
  mosquitto_data:
  mosquitto_log:
  tsdb_data:
```

Levantar:
```bash
docker compose up -d
docker compose --profile dev up -d        # incluye pgadmin
docker compose logs -f api
docker compose down                        # apaga
docker compose down -v                     # apaga + borra volúmenes
```

### 13.2 `Dockerfile` (multi-stage)

```dockerfile
FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

FROM base AS deps
RUN pip install --upgrade pip uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

FROM base AS runtime
COPY --from=deps /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
EXPOSE 8000
CMD ["uvicorn", "agroflow.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 13.3 `.env.example`

```ini
# App
APP_ENV=local
APP_LOG_LEVEL=INFO
APP_CORS_ORIGINS=http://localhost:8081,http://localhost:19006

# Postgres
POSTGRES_USER=agroflow
POSTGRES_PASSWORD=changeme-strong
POSTGRES_DB=agroflow
DATABASE_URL=postgresql+asyncpg://agroflow:changeme-strong@timescaledb:5432/agroflow

# JWT
JWT_SECRET=replace-with-256-bit-random
JWT_ALGORITHM=HS256
JWT_ACCESS_TTL_MINUTES=15
JWT_REFRESH_TTL_DAYS=30

# MQTT (backend como cliente)
MQTT_HOST=mosquitto
MQTT_PORT=1883
MQTT_USERNAME=backend
MQTT_PASSWORD=changeme-strong
MQTT_CLIENT_ID=agroflow-backend

# MediaMTX (v1)
MEDIAMTX_BASE_URL=

# Observabilidad
PROMETHEUS_ENABLED=true
```

`pydantic-settings` carga este archivo en `agroflow/config.py` con
`Settings`. **Nada de secretos hardcodeados en código.**

---

## 14. Plan de arranque paso a paso

Cada paso valida el anterior. Si algo falla, no sigues.

1. **Estructura del repo + Docker Compose mínimo.** Crea el repo,
   añade `docker-compose.yml` con solo `mosquitto`. `docker compose up
   -d`. Conéctate con MQTT Explorer a `mqtt://localhost:1883`,
   publica/suscríbete a un topic de prueba. ✅ Broker.
2. **Postgres + TimescaleDB.** Añade el servicio `timescaledb`. Crea la
   base. Conéctate con DBeaver. Verifica `CREATE EXTENSION IF NOT
   EXISTS timescaledb;`. ✅ DB.
3. **FastAPI esqueleto.** Crea `src/agroflow/main.py` con `/health`.
   Build local con `uv sync` o dentro de Docker. Levanta `api` en
   compose. `curl localhost:8000/health` → 200. ✅ API.
4. **Alembic + primera migración.** `alembic init alembic`, configura
   `env.py` para usar `DATABASE_URL` async, crea migración inicial con
   `organizations` y `users`. `alembic upgrade head`. ✅ Migraciones.
5. **Auth básico.** `POST /v1/auth/login`, `POST /v1/auth/refresh`,
   `GET /v1/me`. Tests con `httpx`. ✅ JWT.
6. **CRUD farms (fields, zones).** Migraciones, modelos, schemas,
   service, router. Tests integración. ✅ Dominio físico.
7. **Devices + registro.** Migraciones para `devices`, `sensors`,
   `actuators`. `POST /v1/devices/register` que genera credenciales
   MQTT y las inyecta en `mosquitto/passwords` + `acl` (con un script
   helper o un volumen compartido editable). Recarga Mosquitto con
   `docker exec`. ✅ Inventario.
8. **Suscriptor MQTT + persistencia de telemetría.** `subscriber.py`
   conectado en lifespan de FastAPI; se suscribe a
   `agroflow/+/+/+/+/reading`; persiste a `telemetry_readings` (ya
   hypertable). Simula la Pi con `scripts/publish_fake_telemetry.py`.
   Verifica filas en DBeaver. ✅ Telemetría.
9. **Endpoint de histórico.** `GET /v1/telemetry/history` con
   `time_bucket`. Pruébalo desde la app o con `httpie`. ✅ Histórico.
10. **Comandos de riego.** `POST /v1/commands/irrigation/run` que
    persiste `Command` y publica a MQTT. La Pi simulada se suscribe al
    topic `command`, publica `state`, el backend recibe state y
    actualiza el comando a `ack`. ✅ Bucle de control.
11. **Reglas e alertas básicas.** Tasks async que evalúan reglas cada
    30 s. ✅ Automatización mínima.
12. **Auditoría.** Helper `audit(...)` y endpoint `GET /v1/audit`. ✅.
13. **Pulido para piloto.** Logs estructurados, healthchecks, métricas
    Prometheus, README, scripts de seed.

A partir de aquí: TLS, push notifications, video, escalado.

---

## 15. Estrategia de testing

### 15.1 Pirámide

- **Unit (70%)** — services, engine de reglas, mappers DTO↔ORM,
  utilidades. Sin DB ni broker. Mocks donde haga falta.
- **Integration (25%)** — endpoints HTTP contra **DB y broker reales**
  via `testcontainers`. Una imagen Postgres+Timescale y una Mosquitto
  efímeras por sesión de test.
- **E2E (5%)** — un flujo crítico: login → registrar device → publicar
  telemetría → ver histórico → mandar comando → ver state.

### 15.2 Convenciones

- Tests en `tests/` espejando el árbol de `src/agroflow/modules/`.
- `pytest` + `pytest-asyncio`. Fixture `client` con `httpx.AsyncClient`
  apuntando a la app FastAPI in-process.
- Fixtures `db_session`, `mqtt_client`, `seed_user`, `seed_org`.
- **No usar la DB del entorno local** — testcontainers o un esquema
  separado (`agroflow_test`).
- CI corre `ruff check`, `mypy`, `pytest --cov` con umbral mínimo
  (ej. 70%).

### 15.3 Datos sensibles

- Nunca commitear `.env` con secretos reales.
- Tests usan secretos generados al vuelo (`os.urandom`).

---

## 16. Observabilidad, logging y métricas

### 16.1 Logging

- **Estructurado JSON** (`structlog`).
- Cada request HTTP loggea: `request_id` (UUID generado en middleware),
  `method`, `path`, `status`, `duration_ms`, `user_id`, `org_id`.
- Errores con stack trace y `request_id` para correlacionar.
- Niveles: `INFO` por defecto, `DEBUG` solo con `APP_LOG_LEVEL=DEBUG`.
- En MQTT subscriber: log por mensaje recibido en DEBUG; INFO solo
  resúmenes (cada N mensajes o cambios de estado).

### 16.2 Métricas

- `/metrics` Prometheus expuesto.
- Métricas mínimas:
  - `http_requests_total{path,method,status}`
  - `http_request_duration_seconds_bucket{path,method}`
  - `mqtt_messages_received_total{topic_kind}`
  - `mqtt_messages_persist_errors_total`
  - `db_pool_in_use`, `db_pool_size`
  - `commands_dispatched_total{result}`
  - `rules_executions_total{result}`

### 16.3 Healthchecks

- `/health` → liveness (devuelve 200 si el proceso vive).
- `/ready` → readiness (chequea DB con `SELECT 1` y broker con
  `MQTT_PINGRESP`). El compose usa esto para `depends_on:
  condition: service_healthy` cuando se quiera (Compose v2 healthcheck).

---

## 17. Seguridad en producción

Checklist obligatoria al pasar a VPS:

- **TLS en todo tráfico externo.** MQTT 8883, HTTPS 443, HLS bajo
  HTTPS. Reverse proxy con **Caddy** (auto-LE) o **Traefik**.
- **Secrets fuera de imágenes y de Git.** Usar `.env` en el host con
  `chmod 600`, o un vault/secrets manager.
- **Mosquitto:** `allow_anonymous false`, ACLs estrictas por device,
  rate limit de mensajes por cliente, max payload sensato.
- **Postgres:** usuario de aplicación con permisos limitados (no
  superuser). Backups automáticos.
- **JWT:** rotación de `JWT_SECRET` y plan de migración.
- **Rate limit** en `/v1/auth/login` y endpoints sensibles
  (`slowapi` o reverse proxy).
- **CORS estricto** con lista blanca de orígenes.
- **Audit log** activo desde día 1.
- **Backups Postgres** programados (pg_dump diario + retención 30
  días). Probar restore.
- **Actualizaciones de imágenes** programadas (Renovate / Dependabot).
- **Fail-safe eléctrico** en la Pi: cuando la red cae, los actuadores
  van a estado seguro definido. Esto es del edge, pero el backend
  debe respetarlo y no asumir comandos exitosos sin ack.

---

## 18. Despliegue (local → VPS)

### 18.1 Local (hoy)

- Tu PC corre Docker Compose. La Pi y el celular están en la misma
  Wi-Fi. La app apunta a `http://<ip-pc>:8000` y `ws://<ip-pc>:9001`.
- Para QA con personas remotas: túnel temporal con **ngrok** o
  **Cloudflare Tunnel** sin levantar infraestructura permanente.

### 18.2 VPS (cuando se decida)

Pasos:
1. Provisionar Droplet 2 GiB ($12/mes) o equivalente.
2. Instalar Docker + Docker Compose Plugin.
3. Copiar el repo + `.env` con secretos reales.
4. Añadir `caddy` o `traefik` al compose, apuntando a `agroflow.tu-dominio.com`.
5. `docker compose up -d`.
6. Configurar backups Postgres (cron + `pg_dump` a object storage).
7. Apuntar la app y los devices a la URL pública.
8. Configurar DNS y certificados (Caddy lo hace automático con LE).

Migración 0 reescritura: las URLs cambian, los secretos cambian, el
modelo arquitectónico no.

### 18.3 CI/CD (opcional v1)

- GitHub Actions con jobs: `lint`, `test`, `build-image`,
  `push-image`, `deploy` (SSH al VPS y `docker compose pull && up -d`).

---

## 19. Integración con la app móvil y con los edge devices

### 19.1 Contrato con la app móvil (Expo / React Native)

- **REST:** la app espera la base URL en `EXPO_PUBLIC_API_BASE_URL`.
  Backend debe servir todos los endpoints de §8 con CORS abierto a esa
  origen.
- **WebSocket MQTT:** la app se conecta directo a Mosquitto vía
  `EXPO_PUBLIC_MQTT_WS_URL` (`ws://<host>:9001` en local, `wss://...`
  en prod). El backend **no proxyea** la telemetría en vivo.
- **Auth:** JWT del backend se manda en `Authorization: Bearer ...` en
  cada request HTTP. Para conectar a Mosquitto, la app usa **el mismo
  JWT como password MQTT** (con username `app_<userId>`), y Mosquitto
  lo valida contra el backend (vía plugin) o contra credenciales de
  app emitidas por endpoint dedicado.
- **Histórico vs vivo:** la app pide histórico vía REST y luego se
  suscribe a MQTT para ir adjuntando puntos en vivo. El backend no
  necesita hacer nada especial — es responsabilidad de la app.

### 19.2 Contrato con los edge devices (Pi)

- Cada Pi se registra una vez con `POST /v1/devices/register` (token
  de provisión emitido por un admin) y recibe credenciales MQTT
  exclusivas.
- La Pi publica:
  - `agroflow/<org>/<field>/<zone>/<sensor>/reading` cada 1–10 s.
  - `agroflow/<org>/<field>/<zone>/<actuator>/state` cada vez que
    actúa.
  - `agroflow/<org>/<device>/heartbeat` cada 30 s.
- La Pi se suscribe a:
  - `agroflow/<org>/<field>/<zone>/<actuator>/command`.
- Si pierde Internet, conserva una cola local y reintenta. (Esto es
  responsabilidad del código de la Pi, no del backend.)

### 19.3 Documentación a publicar para los consumidores

- **OpenAPI** en `/docs` (Swagger) y `/redoc`. FastAPI lo da gratis.
- Documento markdown `MQTT_CONTRACT.md` en este repo con la jerarquía
  de topics, QoS y payloads. Es el contrato canónico.
- Versión semántica del contrato (`v1`). Cambios incompatibles → bump.

---

## 20. Convenciones de código y de Git

### 20.1 Estilo

- **Python 3.11+**, type hints estrictos en bordes (router, service,
  repository, schemas).
- **`ruff`** para linting (config en `pyproject.toml`).
- **`black`** para formato.
- **`mypy --strict`** o casi-estricto en `src/agroflow/modules/`.
- Imports absolutos desde `agroflow.*`.
- Módulos en `snake_case`, clases `PascalCase`, constantes
  `UPPER_SNAKE`.

### 20.2 Git

- Rama por defecto `main`.
- Convención de commits: **Conventional Commits**
  (`feat:`, `fix:`, `chore:`, `docs:`, `refactor:`, `test:`).
- Trabajo en ramas `feature/<nombre>`, `fix/<nombre>`.
- PRs con descripción del cambio, screenshots cuando aplique, y al
  menos 1 review.
- CI obligatoria: `lint`, `type-check`, `test`.

### 20.3 Documentación viva

- Cada módulo lleva un `README.md` corto explicando responsabilidad y
  contratos.
- Migraciones Alembic con mensaje descriptivo
  (`alembic revision --autogenerate -m "add zones"`).
- `CHANGELOG.md` que liste cambios incompatibles del contrato.

---

## 21. Dependencias, licencias y viabilidad comercial

### 21.1 Resumen de licencias del stack del backend

| Componente | Licencia | Implicación |
|---|---|---|
| PostgreSQL | PostgreSQL License (BSD-like) | Libre uso comercial |
| TimescaleDB Community | Apache 2.0 | Libre uso comercial |
| TimescaleDB advanced | TSL | Libre **excepto** ofrecer Timescale-as-a-service |
| Mosquitto | EPL/EDL | Libre uso comercial |
| FastAPI, Pydantic, SQLAlchemy, Alembic, uvicorn | MIT | Libre uso comercial |
| Python | PSF | Libre uso comercial |
| paho-mqtt | EPL/EDL | Libre uso comercial |
| asyncpg | Apache 2.0 | Libre uso comercial |
| python-jose, passlib | MIT | Libre uso comercial |
| structlog | MIT/Apache | Libre uso comercial |
| prometheus-client | Apache 2.0 | Libre uso comercial |
| Docker Engine | Apache 2.0 | Libre uso |

**Ningún componente es GPL/AGPL.** No hay efecto copyleft sobre el
código de AgroFlow.

### 21.2 Nuevas dependencias

Antes de añadir una librería:
- Confirmar licencia (verde: MIT/Apache/BSD/ISC; ámbar: EPL/MPL/LGPL;
  rojo: GPL/AGPL).
- CI con job que falle si aparece GPL/AGPL en el árbol de
  dependencias (pip-licenses + check).

---

## 22. Roadmap por fases

### MVP local (este blueprint)

- Setup Docker Compose: Mosquitto + Timescale + FastAPI.
- Auth JWT real (login, refresh, logout, me).
- CRUD farms (fields, zones) y devices/sensors/actuators.
- Suscriptor MQTT + persistencia de telemetría.
- Endpoint de histórico con `time_bucket`.
- Comandos de riego con auditoría y ack vía MQTT.
- Reglas básicas (humedad → riego, umbral → alerta).
- Auditoría.
- Tests unit + integration; cobertura ≥70% en módulos.
- README con setup local y guía de QA.

### v1 (post-MVP)

- Despliegue a VPS con TLS (Caddy/Traefik).
- Credenciales por dispositivo gestionadas dinámicamente.
- Push notifications (requiere develoment build de Expo).
- Video con MediaMTX (HLS).
- Observabilidad completa (Prometheus + Grafana opcional).
- OTA básica del edge (fuera de scope del backend pero contrato a
  definir).
- Backups Postgres automatizados.
- CI/CD a VPS.

### Escalado

- Continuous aggregates Timescale.
- WebRTC live view (low-latency).
- Multi-zona / multi-finca masivo.
- Considerar separar `telemetry-subscriber` y `rules-engine` a
  procesos/contenedores propios.
- Considerar partición horizontal por org cuando convenga.

---

## 23. TODOs y preguntas abiertas

A resolver en discusión con el equipo o durante el desarrollo:

- [ ] **Cultivo y nº de zonas piloto.** Fija valores reales para
      umbrales, ventanas y validaciones de regla.
- [ ] **Política exacta de retención** de telemetría (¿90 días raw +
      agregados largos?).
- [ ] **Definir `crop_type`** (enum vs free text) en `zones`.
- [ ] **¿Mosquitto auth con JWT plugin desde MVP, o credenciales
      generadas por device?** MVP recomienda credenciales generadas;
      JWT plugin en v1.
- [ ] **Esquema de notificaciones push.** Provider (Expo Push, FCM
      directo, OneSignal). Definir contrato con la app.
- [ ] **Política de errores en el subscriber MQTT.** Si el INSERT
      falla, ¿reintenta? ¿deadletter topic? Definir estrategia.
- [ ] **Idempotencia de comandos.** ¿Cliente envía `Idempotency-Key`?
      ¿Backend dedupe por hash?
- [ ] **Manejo de relojes desincronizados** entre Pi y servidor.
      Propuesta: el backend confía en `ts` solo para orden, y rellena
      `received_at` propio en `telemetry_readings`.
- [ ] **Granularidad de roles.** ¿`operator` puede mandar comandos en
      cualquier zona o solo asignadas?
- [ ] **Plan de migración de ID:** decidir UUID v7 vs v4 desde la
      primera migración.
- [ ] **Política de soft-delete** explícita en cada entidad.
- [ ] **Política exacta de rate limiting** (por usuario, por IP).
- [ ] **¿Webhook outbound?** Para integraciones de terceros futuras.

---

## 24. Glosario rápido

- **Hypertable:** tabla de Timescale particionada automáticamente por
  tiempo.
- **Continuous aggregate:** vista materializada de Timescale que se
  refresca por política y permite consultas rápidas sobre histórico
  agregado.
- **Topic MQTT:** ruta jerárquica donde se publican/se suscriben
  mensajes (`agroflow/<org>/<field>/...`).
- **QoS:** Quality of Service de MQTT. 0 = at-most-once, 1 = at-least-
  once, 2 = exactly-once.
- **Retain:** flag MQTT que pide al broker conservar el último mensaje
  del topic para entregarlo a nuevos suscriptores.
- **JWT:** JSON Web Token, firmado, contiene claims del usuario.
- **JWS / JWKS:** firma y endpoint de claves públicas (relevante si se
  usa Supabase u otro IdP).
- **Lifespan (FastAPI):** ciclo de vida de la app — startup/shutdown
  hooks; aquí se conectan/cierran cliente MQTT, pool DB, workers.
- **Edge:** la Raspberry Pi (o equivalente) que vive en campo cerca
  de los sensores.

---

> Este documento es la **fuente de verdad** del backend al arrancar el
> nuevo repo. Cualquier cambio relevante (modelo de datos, contratos
> REST, topics MQTT) debe reflejarse aquí antes o junto al PR que lo
> introduce. Mantenerlo vivo es lo que evita el deriva entre código y
> diseño.
