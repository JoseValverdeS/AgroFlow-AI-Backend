# AgroFlow AI — Backend

Backend de la plataforma **AgroFlow AI**: API HTTP/REST + suscriptor MQTT
+ persistencia en PostgreSQL/TimescaleDB. La especificación canónica del
sistema vive en [`backend-blueprint.md`](./backend-blueprint.md); este README
explica cómo montar el entorno y cómo trabajar día a día con él.

> Esta primera entrega contiene **sólo la base de datos**: estructura del
> repo, Docker Compose con TimescaleDB y Mosquitto, modelos SQLAlchemy y la
> migración inicial. La API FastAPI llega en la siguiente entrega.

---

## Stack

| Capa | Tecnología |
|---|---|
| Lenguaje | Python 3.11+ |
| ORM | SQLAlchemy 2.x async |
| Driver | `asyncpg` |
| Migraciones | Alembic |
| DB | PostgreSQL 16 + TimescaleDB |
| Broker MQTT | Eclipse Mosquitto 2 |
| Settings | Pydantic v2 + `pydantic-settings` |

Más detalle en `backend-blueprint.md` §4.

---

## Estructura del repo

```
agroflow-backend/
├── docker-compose.yml          # timescaledb + mosquitto + pgadmin (dev)
├── Dockerfile                  # imagen del backend (multi-stage)
├── pyproject.toml              # deps + tooling (ruff, black, mypy, pytest)
├── alembic.ini                 # config Alembic
├── alembic/
│   ├── env.py                  # entorno async, lee Settings
│   ├── script.py.mako
│   └── versions/
│       └── 0001_initial_schema.py
├── infra/
│   └── mosquitto/              # config y ACLs base del broker
├── scripts/
│   └── bootstrap.sh            # primer arranque (referencia)
└── src/agroflow/
    ├── config.py               # Settings (pydantic-settings)
    ├── core/
    │   ├── db.py               # engine, sessionmaker, mixins
    │   ├── ids.py              # UUID v7
    │   └── time.py             # utilidades UTC
    ├── models.py               # re-export de TODOS los modelos (Alembic)
    └── modules/
        ├── identity/models.py     # Organization, User, Session
        ├── farms/models.py        # Field, Zone
        ├── devices/models.py      # Device, Sensor, Actuator
        ├── telemetry/models.py    # TelemetryReading (hypertable)
        ├── irrigation/models.py   # Rule, RuleExecution, Command
        ├── alerts/models.py       # Alert
        ├── media/models.py        # MediaAsset (v1)
        ├── realtime/              # Publicador de eventos a MQTT
        └── audit/models.py        # AuditLog
```

---

## Setup desde cero (primera vez)

Esta sección te lleva desde un repo recién clonado hasta una base de datos
funcionando con todas las tablas creadas. Solo se hace **una vez**.

### Prerrequisitos

| Requisito | Cómo verificar |
|---|---|
| **Docker Desktop** corriendo | `docker version` (icono de la ballena en bandeja). |
| **Python 3.11+** instalado | `py --version` en PowerShell. Si no, descargar de https://python.org. |

> ⚠ Windows + pgAdmin instalado: si tienes pgAdmin 4 en `Program Files`, su
> Python embebido suele aparecer antes en `PATH`. Por eso usamos `py` (el
> launcher de Windows) en lugar de `python` para crear el venv. Una vez
> activado el venv, `python` ya apunta al correcto.

### 1. Configurar variables de entorno

```powershell
copy .env.example .env
```

Edita `.env` y, como mínimo, cambia los siguientes valores en producción
(en local puedes dejar los defaults para empezar):

```ini
POSTGRES_PASSWORD=...        # password del usuario agroflow en Postgres
JWT_SECRET=...               # 256 bits aleatorios (cuando llegue la API)
MQTT_PASSWORD=...            # password del usuario backend en Mosquitto
PGADMIN_EMAIL=admin@example.com   # debe pasar la validación de pgAdmin (TLD válido, no .local)
```

### 2. Generar el archivo de passwords de Mosquitto

Mosquitto tiene `allow_anonymous false` y necesita el archivo
`infra/mosquitto/passwords` con al menos un usuario. Lo generamos con la
propia imagen de Mosquitto:

```powershell
# Crea el archivo vacío (clave: que sea archivo, no carpeta)
New-Item -ItemType File -Force -Path infra\mosquitto\passwords | Out-Null

# Añade el usuario `backend` con la pass del .env
docker run --rm `
  -v "${PWD}\infra\mosquitto\passwords:/mosquitto/config/passwords" `
  eclipse-mosquitto:2 `
  mosquitto_passwd -b /mosquitto/config/passwords backend changeme-strong
```

Si cambiaste `MQTT_PASSWORD` en el `.env`, sustituye `changeme-strong` por
ese mismo valor (deben coincidir).

Verifica que se creó:

```powershell
type infra\mosquitto\passwords
# Debe mostrar una línea: backend:$7$1000$...
```

### 3. Levantar TimescaleDB + Mosquitto + pgAdmin

```powershell
docker compose --profile dev up -d
docker compose ps
```

Los tres contenedores tienen que aparecer en estado `Up` (TimescaleDB con
`(healthy)`). Si Mosquitto entra en `Restarting`, casi siempre es porque el
paso 2 falló o la pass no coincide.

### 4. Configurar pgAdmin

1. Abre `http://localhost:5050`.
2. Login con el email/pass de tu `.env` (`admin@example.com` / `admin`).
3. Si te pide "master password", pon `admin`.
4. Click derecho en **Servers → Register → Server…**
   - **General → Name**: `AgroFlow Local`
   - **Connection**:
     - Host: `timescaledb` (no `localhost`: pgAdmin vive dentro de Docker)
     - Port: `5432`
     - Maintenance database: `agroflow`
     - Username: `agroflow`
     - Password: el de `POSTGRES_PASSWORD` en `.env`
     - **Save password**: ✓
5. Click **Save**. Debes ver `AgroFlow Local → Databases → agroflow`.

### 5. Crear el venv de Python e instalar dependencias

```powershell
# Una sola vez en la vida: permitir activar venvs en PowerShell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# Crear y activar el venv
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# Confirmar (debe imprimir una ruta dentro de .venv)
python -c "import sys; print(sys.prefix)"

# Instalar deps + tooling de dev
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

### 6. Aplicar las migraciones (crear las tablas)

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://agroflow:changeme-strong@localhost:5432/agroflow"
alembic upgrade head
```

Esperas la línea `Running upgrade  -> 0001_initial_schema, initial schema`.

> Aquí va `localhost` (no `timescaledb`) porque ahora es tu PC el que se
> conecta a Postgres a través del puerto expuesto por Compose.

### 7. Verificar que todo quedó bien

En pgAdmin, **Tools → Query Tool** sobre la base `agroflow`:

```sql
-- Extensión TimescaleDB activa
SELECT extname, extversion FROM pg_extension WHERE extname='timescaledb';

-- telemetry_readings es hypertable
SELECT hypertable_name, num_chunks
FROM timescaledb_information.hypertables;

-- Continuous aggregate creada
SELECT view_name FROM timescaledb_information.continuous_aggregates;

-- Tablas creadas (19: 18 dominio + alembic_version)
SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1;
```

Las tres primeras devuelven al menos una fila; la última devuelve 19. Si es
así, **el setup está completo** y puedes pasar al uso diario.

---

## Uso diario

Esta sección es la rutina cuando ya tienes todo montado y vienes a trabajar
o probar cambios.

### Arrancar el entorno

```powershell
# Activar venv (siempre primero)
.\.venv\Scripts\Activate.ps1

# Levantar contenedores (si están apagados)
docker compose --profile dev up -d
docker compose ps
```

### Apagar al terminar la jornada

```powershell
# Apaga contenedores (los datos se preservan en volúmenes)
docker compose --profile dev down

# Salir del venv
deactivate
```

### Ver logs en vivo

```powershell
docker compose logs -f timescaledb     # consultas, conexiones, etc.
docker compose logs -f mosquitto       # publicaciones, conexiones MQTT
docker compose logs -f pgadmin
```

`Ctrl+C` para salir del modo seguimiento.

### Conectarse a la DB desde la terminal

Sin pgAdmin, directo con `psql` dentro del contenedor:

```powershell
docker exec -it agroflow_timescale psql -U agroflow -d agroflow
```

Comandos útiles dentro de `psql`:

```
\dt              -- listar tablas
\d zones         -- describir tabla `zones`
\q               -- salir
```

### Inspeccionar / modificar datos rápidamente

Lo más cómodo es desde **pgAdmin → Tools → Query Tool**. Si pgAdmin no
recuerda la sesión:

1. Abre `http://localhost:5050`, login con email/pass de `.env`.
2. Si pide master password, la que pusiste (por defecto `admin`).
3. Doble click en `AgroFlow Local`. La pass del server queda guardada.

### Cambios en el esquema (añadir/cambiar/quitar tablas o columnas)

El flujo recomendado:

1. Edita el modelo SQLAlchemy en `src/agroflow/modules/<modulo>/models.py`.
2. Si añadiste un modelo nuevo, expórtalo en `src/agroflow/models.py`.
3. Genera la migración con autogenerate:

   ```powershell
   alembic revision --autogenerate -m "add foo column to zones"
   ```

4. **Abre el archivo generado** en `alembic/versions/` y revísalo. Autogenerate
   no entiende TimescaleDB ni siempre detecta cambios sutiles — corrige a mano
   si hace falta.
5. Aplica:

   ```powershell
   alembic upgrade head
   ```

6. Verifica en pgAdmin que el cambio quedó como esperabas.

> Las migraciones que tocan TimescaleDB (hypertables, políticas, continuous
> aggregates) se escriben **a mano** con `op.execute(...)`. Autogenerate no
> las entiende.

### Deshacer la última migración

```powershell
alembic downgrade -1     # baja una revisión
alembic current          # ver dónde estás
alembic history          # ver el historial completo
```

### Empezar de cero (reset total)

Si dejas la DB en un estado raro y quieres volver a foja cero **borrando todos
los datos**:

```powershell
docker compose --profile dev down -v   # ⚠ -v borra volúmenes (datos)
docker compose --profile dev up -d
alembic upgrade head
```

(El archivo `infra/mosquitto/passwords` se conserva, no hace falta regenerarlo.)

### Linters / formatters / type checker

```powershell
ruff check src tests        # linter
ruff check --fix src tests  # auto-fix lo que pueda
black src tests             # formato
mypy src                    # type check
```

### Tests (cuando los haya)

```powershell
pytest                      # corre todos
pytest -k test_zones        # solo los que matcheen
pytest --cov=src            # con cobertura
```

### Probar que MQTT funciona

Útil cuando llegue el suscriptor. Desde el host, publicar un mensaje:

```powershell
docker exec agroflow_mosquitto mosquitto_pub `
  -h localhost -p 1883 -u backend -P changeme-strong `
  -t "agroflow/test/hello" -m "ping"
```

Suscribirse desde otra terminal:

```powershell
docker exec -it agroflow_mosquitto mosquitto_sub `
  -h localhost -p 1883 -u backend -P changeme-strong `
  -t "agroflow/#" -v
```

### Troubleshooting rápido

| Síntoma | Causa probable | Solución |
|---|---|---|
| `python -m venv` falla con "No module named venv" | `python` resuelve al embebido de pgAdmin | Usa `py -m venv .venv` |
| pgAdmin loop de "email no válido" | Email con TLD reservado (`.local`, `.test`) | Usa `admin@example.com` y `docker compose --profile dev rm -sfv pgadmin && docker compose --profile dev up -d pgadmin` |
| Mosquitto en `Restarting` | Falta `infra/mosquitto/passwords` o es carpeta vacía | Borra y regenera: `Remove-Item -Recurse -Force infra\mosquitto\passwords` y repite paso 2 del setup |
| `alembic upgrade head` da `connection refused` | DB no levantada o `DATABASE_URL` con host equivocado | `docker compose ps` (debe estar `Up healthy`) y `DATABASE_URL` con `localhost`, no `timescaledb` |
| Cambias `POSTGRES_PASSWORD` y no aplica | El volumen ya tiene la pass vieja | `docker compose down -v` (⚠ borra datos) y vuelve a subir |

---

## Esquema de la base de datos

El detalle completo está en `backend-blueprint.md` §7. Resumen:

| Tabla | Propósito |
|---|---|
| `organizations` | Tenant raíz. Soft-delete. |
| `users` | Usuarios con rol y status, multi-tenant. |
| `sessions` | Refresh tokens activos (hash). |
| `fields` | Fincas. Soft-delete. |
| `zones` | Zonas dentro de una finca. Soft-delete. |
| `devices` | Hardware (Pi / MCU / cámara). |
| `sensors` | Sensores lógicos asociados a un device. |
| `actuators` | Actuadores con estado actual. |
| `commands` | Comandos a actuadores con trazabilidad ack. |
| `rules` | Reglas de riego o alerta. Soft-delete. |
| `rule_executions` | Evidencia de cada evaluación. |
| `alerts` | Alertas con ack y resolución. |
| `media_assets` | Assets de cámara (v1). |
| `audit_log` | Bitácora inmutable de acciones. |
| `telemetry_readings` | **Hypertable** TimescaleDB de lecturas. |
| `telemetry_readings_1m` | Continuous aggregate por minuto. |

Decisiones técnicas (resuelven TODOs §23 del blueprint):

- **UUID v7** en todas las PKs (generados en Python con `uuid_utils`).
- **`crop_type`** como texto libre (validación en API con Pydantic).
- **Soft-delete** en `organizations`, `fields`, `zones`, `rules`.
- **Compresión** TimescaleDB tras 7 días (configurable por env).
- **Retención** 90 días sobre datos *raw* (configurable por env).

---

## Roadmap inmediato

Esta entrega cubre los pasos 2 y 4 del plan de arranque (§14 del blueprint).
Los siguientes hitos:

1. Esqueleto FastAPI + `/health` + lifespan.
2. Módulo `identity` (login, refresh, /me).
3. CRUD `farms` (fields, zones).
4. Registro de `devices` con generación dinámica de credenciales MQTT.
5. Suscriptor MQTT que persiste a `telemetry_readings`.
6. Endpoint de histórico con `time_bucket`.
7. Comandos de riego con publicación MQTT y ack.
8. Reglas y alertas básicas.
9. Auditoría.

---

## Convenciones

- Type hints estrictos en bordes (router/service/repository/schemas).
- `ruff` + `black` + `mypy` (configurados en `pyproject.toml`).
- Conventional Commits (`feat:`, `fix:`, `chore:`, …).
- Migraciones que tocan TimescaleDB se escriben **a mano** con `op.execute(...)`.
