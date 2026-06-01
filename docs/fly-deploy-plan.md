# Plan de despliegue en Fly.io — AgroFlow AI Backend

Documento operativo completo para llevar el backend de AgroFlow AI a
producción en Fly.io. Sirve como guía de primer despliegue, runbook
diario y referencia para el equipo cuando alguien nuevo se sume.

> **Audiencia:** Emanuel (operador principal) y futuros colaboradores.
> El nivel de detalle asume cero contexto previo de Fly.io.

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Por qué Fly.io](#2-por-qué-flyio)
3. [Glosario](#3-glosario)
4. [Arquitectura objetivo](#4-arquitectura-objetivo)
5. [Prerrequisitos](#5-prerrequisitos)
6. [Etapa 1 — Setup de cuenta + CLI](#6-etapa-1--setup-de-cuenta--cli)
7. [Etapa 2 — Archivos de deploy](#7-etapa-2--archivos-de-deploy)
8. [Etapa 3 — Deploy guiado](#8-etapa-3--deploy-guiado)
9. [Etapa 4 — Verificación E2E](#9-etapa-4--verificación-e2e)
10. [Variables y secrets](#10-variables-y-secrets)
11. [Migraciones de base de datos](#11-migraciones-de-base-de-datos)
12. [Dominio propio + DNS](#12-dominio-propio--dns)
13. [TLS para MQTT](#13-tls-para-mqtt)
14. [Mosquitto dynsec (provisioning real)](#14-mosquitto-dynsec-provisioning-real)
15. [Monitoreo y alertas](#15-monitoreo-y-alertas)
16. [Backups y recuperación](#16-backups-y-recuperación)
17. [CI/CD con GitHub Actions](#17-cicd-con-github-actions)
18. [Operación día-a-día](#18-operación-día-a-día)
19. [Troubleshooting](#19-troubleshooting)
20. [Costos detallados](#20-costos-detallados)
21. [Estrategia de escalado](#21-estrategia-de-escalado)
22. [Seguridad y hardening](#22-seguridad-y-hardening)
23. [Disaster recovery](#23-disaster-recovery)
24. [Checklist de go-live](#24-checklist-de-go-live)
25. [Estado actual](#25-estado-actual)
26. [Referencias](#26-referencias)

---

## 1. Resumen ejecutivo

**Objetivo:** desplegar los tres componentes del backend (FastAPI +
TimescaleDB + Mosquitto) en Fly.io, accesibles desde internet, con
HTTPS, observabilidad, y costo inicial $0.

**Plataforma elegida:** Fly.io con su free tier (3 VMs siempre prendidas
+ 3 GB de volúmenes persistentes + 160 GB de tráfico saliente / mes).

**Tiempo total estimado:** 2-3 horas la primera vez, incluyendo lectura
de este documento y solución de imprevistos. Re-deploys posteriores: 2-5
minutos por servicio.

**Estado final esperado:**
- `https://agroflow-api.fly.dev/health` responde 200 OK con `db: true`.
- `mqtt://agroflow-mqtt.fly.dev:1883` acepta conexiones autenticadas.
- Métricas Prometheus en `/metrics` accesibles.
- Migraciones de Alembic corrieron automáticamente al deploy.
- Suite de tests E2E pasa contra el dominio público.

---

## 2. Por qué Fly.io

### Pros relevantes para AgroFlow

- **Free tier real de 24/7.** A diferencia de Render o Heroku Hobby
  (que duermen apps después de 15 min sin tráfico), las VMs gratuitas
  de Fly se mantienen siempre prendidas. Crítico para un backend IoT
  que tiene que estar escuchando MQTT en todo momento.
- **TCP nativo en cualquier puerto.** Mosquitto puede correr en su
  puerto estándar 1883, igual que en local. Otras PaaS solo soportan
  HTTP/HTTPS y obligan a pasar a MQTT-over-WebSockets.
- **Volúmenes persistentes** sin costo dentro del free tier hasta 3 GB
  totales. Sobreviven a reinicios, redeploys y restarts.
- **Red privada interna** entre apps de la misma organización vía
  DNS `*.internal`. Permite que el backend hable a la DB sin exponer
  la DB a internet.
- **Una sola consola web y una sola CLI.** Logs, métricas, deploys,
  secrets, dominios, certificados, todo en el mismo lugar.
- **HTTPS automático** con certificados Let's Encrypt en cualquier
  dominio `*.fly.dev` o dominio propio.
- **CLI `fly`** muy intuitiva, parecida a Heroku.

### Caveats y limitaciones honestas

- **256 MB de RAM por VM gratuita.** TimescaleDB funciona pero con
  workload pesado puede sufrir OOM. Mitigación: tunear `shared_buffers`
  y `work_mem` chicos en `postgresql.conf`.
- **3 GB de volumen TOTAL (no por servicio).** Hay que repartir. Plan:
  1 GB DB + 0.5 GB Mosquitto + 1.5 GB libre para crecimiento.
- **160 GB de tráfico saliente / mes.** Más que suficiente para MVP
  con cientos de sensores, pero si el frontend mueve mucha telemetría
  hay que vigilarlo.
- **Tarjeta de crédito obligatoria.** Anti-abuso. No cobra mientras
  estés en free tier, pero Fly avisa por email si te vas a pasar.
- **Sin backups automáticos del volumen.** Hay que armarlos a mano
  (sección 16).

### Cuándo Fly.io ya no alcanza

Indicadores para considerar migrar componentes:

- DB con uso de RAM constante > 80% → mover a Timescale Cloud o
  Aiven managed.
- Mosquitto con > 100 conexiones simultáneas → mover a HiveMQ Cloud o
  EMQX Cloud, o pagar VM más grande en Fly.
- Latencia HTTP p95 > 500 ms → upgrade del backend a 512 MB / 1 CPU
  ($2-5/mes).

---

## 3. Glosario

| Término | Qué es |
|---|---|
| **Fly app** | Una "aplicación" en Fly. Encapsula 1+ VMs, volúmenes, secrets y un dominio. Equivale a un servicio. |
| **Machine** | VM individual dentro de un app. Cada app puede tener varias para redundancia. |
| **Volume** | Disco persistente. Se monta en una VM. Sobrevive a reinicios. |
| **Secret** | Variable de entorno cifrada en reposo, gestionada por Fly. No se ve en `fly.toml`. |
| **Region** | Centro de datos físico. Ej. `gru` = São Paulo. Apps pueden vivir en una o varias regiones. |
| **Private network** | Red privada IPv6 entre apps de la misma organización. DNS `<app>.internal`. |
| **Release command** | Comando que corre antes de levantar una nueva versión. Si falla, el deploy aborta. Útil para migraciones. |
| **Health check** | Llamada HTTP que Fly hace cada N segundos. Si falla X veces, reinicia la máquina. |
| **Builder** | Herramienta que arma la imagen Docker. Fly usa Buildpacks o tu `Dockerfile`. |
| **`fly launch`** | Asistente interactivo que crea la app, genera `fly.toml`, asigna nombre. |
| **`fly deploy`** | Construye la imagen, la sube, lanza la nueva versión con rolling update. |
| **`fly proxy`** | Túnel local a un servicio interno (ej. para conectarse a la DB con psql). |
| **`*.fly.dev`** | Dominio público gratis. Cada app obtiene `<app>.fly.dev`. |
| **Nixpacks** | Builder automático de Fly que detecta el stack. No lo usamos: vamos con Dockerfile explícito. |
| **TimescaleDB** | Extensión de PostgreSQL para series temporales. Maneja hypertables, compresión, retención. |
| **MQTT** | Protocolo pub/sub liviano para IoT. Mosquitto es la implementación open-source más usada. |

---

## 4. Arquitectura objetivo

### Diagrama

```
                              Internet
                                 │
        ┌────────────────────────┼────────────────────────┐
        │                        │                        │
   (HTTPS 443)              (TCP 1883)              (TCP 8883 futuro)
        │                        │                        │
        ▼                        ▼                        │
  ┌──────────────┐       ┌──────────────┐                │
  │ agroflow-api │       │agroflow-mqtt │                │
  │  (FastAPI)   │       │ (Mosquitto)  │                │
  │   256 MB     │       │   256 MB     │                │
  └──────┬───────┘       └──────┬───────┘                │
         │                      │                        │
         │   red privada Fly (6PN, *.internal)           │
         │      ┌───────────────┘                        │
         ▼      ▼                                        │
   ┌──────────────────┐                                  │
   │   agroflow-db    │                                  │
   │  (TimescaleDB)   │                                  │
   │     256 MB       │                                  │
   └─────────┬────────┘                                  │
             │                                           │
             ▼                                           │
       ┌──────────────┐                                  │
       │  volume 1GB  │  (datos PG, hypertables)         │
       └──────────────┘                                  │
                                                         │
       ┌──────────────┐                                  │
       │  volume 0.5GB│  (config y datos mosquitto)      │
       └──────────────┘                                  │
                                                         │
       Tráfico de devices IoT ───────────────────────────┘
       (XIAO ESP32-C3, Raspberry Pi, etc.)
```

### Tabla de servicios

| App Fly | Imagen | Recursos | Volumen | Acceso externo | DNS interno |
|---|---|---|---|---|---|
| `agroflow-db` | `timescale/timescaledb:latest-pg16` | 1 vCPU shared, 256 MB | sí, 1 GB | privado | `agroflow-db.internal` |
| `agroflow-mqtt` | `eclipse-mosquitto:2` (extendida) | 1 vCPU shared, 256 MB | sí, 0.5 GB | público 1883 | `agroflow-mqtt.internal` |
| `agroflow-api` | Dockerfile propio (Python 3.11) | 1 vCPU shared, 256 MB | no | público 443 | `agroflow-api.internal` |

### Por qué cada decisión

- **3 apps separadas** (en vez de 1 con docker-compose): cada una se
  reinicia, escala y monitorea independientemente. Si Mosquitto crashea,
  el backend sigue contestando HTTP y solo se queda sin recibir MQTT.
- **DB sin puerto público**: nadie de afuera puede conectarse
  directo. Solo el backend, a través de la red privada.
- **Mosquitto público sin TLS por ahora**: para el MVP. En producción
  real activamos puerto 8883 con cert TLS (sección 13).
- **Backend sin volumen**: es stateless. Si crashea, levanta una nueva
  máquina y sigue funcionando. Todo el estado está en la DB.

---

## 5. Prerrequisitos

Antes de arrancar la Etapa 1, asegurate de tener:

| Requisito | Cómo verificar |
|---|---|
| Cuenta GitHub | login en https://github.com |
| Repo `Backend-AgroFlow` con la rama `main` actualizada | `git status` y `git log -1` |
| Docker Desktop instalado y corriendo | `docker version` |
| PowerShell 7+ (recomendado, no obligatorio) | `$PSVersionTable.PSVersion` |
| Una tarjeta de crédito | la activás en Fly al final de Etapa 1 |
| Tu IP pública accesible (para verificar deploy) | https://api.ipify.org |
| Conocer la región más cercana | tabla en sección 6 |

**No** necesitás:
- Tener Kubernetes, ArgoCD, ni nada por el estilo.
- Comprar dominio propio aún (sale gratis arrancar con `*.fly.dev`).
- Configurar TLS de MQTT desde el día 1 (queda para fase posterior).

---

## 6. Etapa 1 — Setup de cuenta + CLI

> **Responsable:** Emanuel.
> **Tiempo:** 10-15 minutos.
> **Resultado:** podés correr `fly auth whoami` y te muestra tu email.

### 6.1 Crear cuenta

1. Ir a https://fly.io
2. Click en **Sign Up** (arriba a la derecha).
3. Elegir **Continue with GitHub** (recomendado: te ahorra crear otra
   contraseña y vincula automáticamente para CI/CD después).
4. Autorizar acceso de Fly a tu perfil de GitHub.
5. Te pide un nombre de organización (default está bien) y región
   preferida.

### 6.2 Agregar tarjeta de crédito

Fly exige tarjeta como medida anti-abuso (sino hay gente que crea
cientos de cuentas free para minar cripto, mandar spam, etc.).

1. En el dashboard, ir a **Billing → Payment Methods**.
2. Agregar una tarjeta de crédito o débito internacional.
3. **No te cobra nada** mientras estés en free tier.
4. Si vas a pasarte, te manda email de aviso 24-48 hs antes.

### 6.3 Instalar la CLI

En PowerShell:

```powershell
iwr https://fly.io/install.ps1 -useb | iex
```

Esto descarga `flyctl.exe` y lo agrega al `PATH` de tu usuario.

**Cerrá y reabrí PowerShell** para que tome el `PATH` nuevo.

### 6.4 Login

```powershell
fly auth login
```

Te abre el navegador para autorizar. Aceptás y volvés a la terminal.
Debería decir `successfully logged in as <tu-email>`.

### 6.5 Verificación

```powershell
fly version
# Esperado: flyctl v0.x.x ...

fly auth whoami
# Esperado: tu email

fly orgs list
# Esperado: tu organización (personal) y eventualmente otras
```

### 6.6 Elegir región

Latencia es importante para HTTP y para MQTT. Tabla de regiones
relevantes:

| Código | Ciudad | Latencia desde |
|---|---|---|
| `gru` | São Paulo, Brasil | excelente para Argentina/Brasil/Uruguay/Chile |
| `scl` | Santiago, Chile | excelente para Chile/Perú |
| `gdl` | Guadalajara, México | excelente para México/Centroamérica |
| `mia` | Miami, USA | bueno para Caribe/Centroamérica/norte SudAm |
| `bog` | Bogotá, Colombia | excelente para Colombia/Ecuador/Venezuela |

Comando para listar todas las regiones disponibles:

```powershell
fly platform regions
```

**Decisión por defecto:** `gru` si estás en Sudamérica.

### 6.7 Resultado esperado

Tenés:
- Cuenta activa con tarjeta vinculada.
- CLI funcionando, autenticada.
- Región elegida (ej. `gru`).

→ **Avanzar a Etapa 2**.

---

## 7. Etapa 2 — Archivos de deploy

> **Responsable:** asistente (yo).
> **Tiempo:** 15 minutos.
> **Resultado:** repo con todos los archivos listos para que vos solo
> ejecutes `fly deploy` después.

### 7.1 Estructura de archivos a crear

```
Backend-AgroFlow/
├── Dockerfile                       ← nuevo (imagen del backend)
├── .dockerignore                    ← nuevo
└── deploy/
    └── fly/
        ├── api/
        │   └── fly.toml             ← nuevo (config Fly del backend)
        ├── db/
        │   ├── fly.toml             ← nuevo (config Fly del Timescale)
        │   └── postgresql.conf.example  ← nuevo (tuning de RAM)
        ├── mqtt/
        │   ├── Dockerfile           ← nuevo (mosquitto + config)
        │   ├── fly.toml             ← nuevo
        │   ├── mosquitto.conf       ← nuevo
        │   └── pwfile.example       ← nuevo (plantilla de credenciales)
        └── scripts/
            ├── bootstrap.ps1        ← nuevo (crea las 3 apps + volúmenes)
            ├── set-secrets.ps1      ← nuevo (interactivo, setea secrets)
            └── deploy-all.ps1       ← nuevo (deploy en orden correcto)
```

### 7.2 Referencia de `Dockerfile` del backend

Multi-stage para imagen final liviana:

```dockerfile
# Stage 1: builder con build-deps
FROM python:3.11-slim AS builder
WORKDIR /app
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
RUN pip install --no-cache-dir -e .

# Stage 2: runtime minimal
FROM python:3.11-slim AS runtime
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1001 agroflow
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --chown=agroflow:agroflow src ./src
COPY --chown=agroflow:agroflow alembic ./alembic
COPY --chown=agroflow:agroflow alembic.ini ./
USER agroflow
EXPOSE 8000
CMD ["uvicorn", "agroflow.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*"]
```

### 7.3 Referencia de `fly.toml` del backend

```toml
app = "agroflow-api"
primary_region = "dfw"

[build]
  dockerfile = "../../../Dockerfile"

[deploy]
  release_command = "alembic upgrade head"
  strategy = "rolling"

[env]
  APP_ENV = "prod"
  APP_LOG_LEVEL = "INFO"
  PORT = "8000"

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = false
  auto_start_machines = true
  min_machines_running = 1

  [http_service.concurrency]
    type = "requests"
    soft_limit = 100
    hard_limit = 200

[[http_service.checks]]
  interval = "15s"
  timeout = "5s"
  grace_period = "30s"
  method = "GET"
  path = "/health"

[[vm]]
  size = "shared-cpu-1x"
  memory = "256mb"
```

### 7.4 Referencia de `fly.toml` de TimescaleDB

```toml
app = "agroflow-db"
primary_region = "dfw"

[build]
  image = "timescale/timescaledb:latest-pg16"

[env]
  POSTGRES_DB = "agroflow"
  POSTGRES_USER = "agroflow"
  # POSTGRES_PASSWORD viene de fly secrets
  PGDATA = "/var/lib/postgresql/data/pgdata"

[mounts]
  source = "agroflow_db_data"
  destination = "/var/lib/postgresql/data"

[[services]]
  internal_port = 5432
  protocol = "tcp"
  # SIN [[services.ports]] → no se expone a internet, solo red privada

[[vm]]
  size = "shared-cpu-1x"
  memory = "256mb"
```

### 7.5 Referencia de `fly.toml` de Mosquitto

```toml
app = "agroflow-mqtt"
primary_region = "dfw"

[build]
  dockerfile = "Dockerfile"

[mounts]
  source = "agroflow_mqtt_data"
  destination = "/mosquitto/data"

[[services]]
  internal_port = 1883
  protocol = "tcp"

  [[services.ports]]
    port = 1883

[[vm]]
  size = "shared-cpu-1x"
  memory = "256mb"
```

### 7.6 Referencia de `mosquitto.conf`

```
# Listener MQTT estándar
listener 1883
allow_anonymous false
password_file /mosquitto/config/pwfile

# Persistencia
persistence true
persistence_location /mosquitto/data/

# Logs por stderr para que Fly los recoja
log_dest stderr
log_type all
connection_messages true
log_timestamp_format %Y-%m-%dT%H:%M:%S

# Límites razonables para free tier
max_connections 200
max_inflight_messages 100
max_queued_messages 1000
```

### 7.7 Referencia de `Dockerfile` de Mosquitto

```dockerfile
FROM eclipse-mosquitto:2
COPY mosquitto.conf /mosquitto/config/mosquitto.conf
COPY pwfile /mosquitto/config/pwfile
RUN chmod 0700 /mosquitto/config/pwfile && \
    chown mosquitto:mosquitto /mosquitto/config/pwfile
EXPOSE 1883
CMD ["/usr/sbin/mosquitto", "-c", "/mosquitto/config/mosquitto.conf"]
```

### 7.8 Referencia del script `bootstrap.ps1`

Lo que hace cuando lo corras:

1. Crea los 3 apps en Fly (sin desplegar).
2. Crea los 2 volúmenes.
3. Te pide los secrets interactivamente.
4. Te muestra el siguiente paso.

```powershell
param([string]$Region = "gru")

Write-Host "Creando agroflow-db..."
Set-Location deploy/fly/db
fly apps create agroflow-db --org personal
fly volumes create agroflow_db_data --size 1 --region $Region --yes

Write-Host "Creando agroflow-mqtt..."
Set-Location ../mqtt
fly apps create agroflow-mqtt --org personal
fly volumes create agroflow_mqtt_data --size 1 --region $Region --yes

Write-Host "Creando agroflow-api..."
Set-Location ../api
fly apps create agroflow-api --org personal

Write-Host "OK. Ahora corre set-secrets.ps1 para configurar credenciales."
```

### 7.9 Resultado esperado

Después de la Etapa 2, el repo tiene todos los archivos arriba listos
para que en la Etapa 3 solo ejecutes scripts. No habrá nada hardcodeado
ni nada que necesite ediciones manuales (todas las credenciales se piden
interactivamente).

→ **Avanzar a Etapa 3**.

---

## 8. Etapa 3 — Deploy guiado

> **Responsable:** ambos. Yo te paso comando por comando, vos ejecutás.
> **Tiempo:** 30-60 minutos.
> **Resultado:** las 3 apps corriendo, `/health` responde 200.

### 8.1 Generar passwords seguros (antes de todo)

Necesitamos 3 passwords fuertes:

```powershell
# Password de Postgres
python -c "import secrets; print(secrets.token_urlsafe(32))"

# Password del usuario backend en Mosquitto
python -c "import secrets; print(secrets.token_urlsafe(32))"

# JWT secret
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Guardalos en un gestor de contraseñas (1Password, Bitwarden, KeePass).
**Nunca** los pegues en el código, ni los commitees, ni los mandes por
chat. Los inyectamos como secrets en Fly.

### 8.2 Bootstrap (crear apps + volúmenes)

```powershell
cd C:\GITHUB\Backend-AgroFlow
./deploy/fly/scripts/bootstrap.ps1 -Region gru
```

Esto crea las 3 apps vacías y los 2 volúmenes. Verificá:

```powershell
fly apps list
# Esperado: agroflow-api, agroflow-db, agroflow-mqtt

fly volumes list -a agroflow-db
fly volumes list -a agroflow-mqtt
# Cada uno con su volumen de 1 GB
```

### 8.3 Deploy de TimescaleDB

```powershell
cd deploy/fly/db
fly secrets set POSTGRES_PASSWORD="<pass de paso 8.1>" -a agroflow-db
fly deploy -a agroflow-db
```

Verificación:

```powershell
fly logs -a agroflow-db --max-recent 50
```

Busca la línea:

```
LOG: database system is ready to accept connections
```

Si está, la DB arrancó OK. Si no, ver sección 19 (Troubleshooting).

### 8.4 Generar `pwfile` de Mosquitto

Mosquitto necesita un archivo de credenciales hasheadas. Lo generamos
con Docker:

```powershell
$mqttPass = "<pass de paso 8.1, el segundo>"
docker run --rm eclipse-mosquitto:2 mosquitto_passwd -b -c /tmp/pw backend $mqttPass | Out-File -FilePath deploy/fly/mqtt/pwfile -Encoding ascii
Get-Content deploy/fly/mqtt/pwfile
# Debe verse algo como: backend:$7$101$BASE64HASH...
```

### 8.5 Deploy de Mosquitto

```powershell
cd ../mqtt
fly deploy -a agroflow-mqtt
```

Verificación desde otra terminal (después de 1-2 min):

```powershell
docker run --rm eclipse-mosquitto:2 mosquitto_sub `
  -h agroflow-mqtt.fly.dev -p 1883 `
  -u backend -P "<mqtt pass>" `
  -t 'agroflow/#' -v
```

Debe conectar sin error y quedar escuchando. Apretás Ctrl+C para salir.

### 8.6 Deploy del backend

```powershell
cd ../api
$pgPass = "<el primero>"
$mqttPass = "<el segundo>"
$jwt = "<el tercero>"

fly secrets set `
  DATABASE_URL="postgresql+asyncpg://agroflow:${pgPass}@agroflow-db.internal:5432/agroflow" `
  JWT_SECRET=$jwt `
  MQTT_HOST="agroflow-mqtt.internal" `
  MQTT_USERNAME="backend" `
  MQTT_PASSWORD=$mqttPass `
  MQTT_CLIENT_ID="agroflow-backend-prod" `
  APP_CORS_ORIGINS="https://app.agroflow.com,http://localhost:8081" `
  -a agroflow-api

cd ../../..   # volver a la raíz del repo
fly deploy -c deploy/fly/api/fly.toml
```

Lo que pasa internamente:

1. Fly arma la imagen Docker leyendo el `Dockerfile`.
2. La sube al registry interno de Fly.
3. Antes de arrancar la nueva versión, corre `alembic upgrade head`
   como `release_command`. Si las migraciones fallan, el deploy aborta
   y la versión anterior sigue activa.
4. Si las migraciones OK, levanta la VM nueva y la pone en producción.

Verificación:

```powershell
curl https://agroflow-api.fly.dev/health
# Esperado: {"status":"ok","db":true,"env":"prod","version":"0.1.0"}
```

### 8.7 Smoke test del subscriber MQTT

Mirar los logs del backend confirma que se conectó al broker:

```powershell
fly logs -a agroflow-api | Select-String "mqtt_"
```

Debe haber:

```
mqtt_publisher_connected
mqtt_subscribed topics=['agroflow/+/+/+/+/reading', ...]
```

→ **Avanzar a Etapa 4**.

---

## 9. Etapa 4 — Verificación E2E

> **Responsable:** ambos.
> **Tiempo:** 20-30 minutos.
> **Resultado:** las pruebas que hicimos en Fase 5 corren contra el
> backend en producción y dan los mismos resultados.

### 9.1 Variables base en PowerShell

```powershell
$base = "https://agroflow-api.fly.dev"
```

### 9.2 Suite de pruebas

| # | Prueba | Comando | Esperado |
|---|---|---|---|
| 1 | Health check | `Invoke-RestMethod $base/health` | `db: true` |
| 2 | Register usuario | `POST /v1/auth/register` | 201 + tokens |
| 3 | Login | `POST /v1/auth/login` | 200 + tokens |
| 4 | Audit log | `GET /v1/audit-logs` | filas con login + register |
| 5 | Métricas Prometheus | `GET /metrics` | métricas `agroflow_*` |
| 6 | Crear farm + zone con thresholds | flow completo | 4 reglas system generadas |
| 7 | Provisioning batch | `POST /v1/provisioning/batches` | 3 códigos `AGR-XXXX-XXXX` |
| 8 | Claim device | `POST /v1/devices/claim` | device + mqtt creds |
| 9 | MQTT publish lectura | `mosquitto_pub` a `agroflow-mqtt.fly.dev` | lectura llega a DB |
| 10 | Alerta generada | `GET /v1/alerts` | alerta abierta por umbral roto |
| 11 | Rate limit | 6 registers seguidos | sexto = 429 |

### 9.3 Comandos completos

(idénticos a los de Fase 5 pero apuntando a `https://agroflow-api.fly.dev`
en vez de `localhost`)

Ver `docs/e2e-fase-5.md` (a generar) o reusar los comandos del último
mensaje de Slack/chat donde validamos Fase 5.

### 9.4 Criterio de éxito

Las 11 pruebas pasan. Confirmar también que en `fly logs -a agroflow-api`
no hay `unhandled_exception` ni traces de error.

→ **Marcar deploy como `production-ready`**.

---

## 10. Variables y secrets

### 10.1 `agroflow-db`

| Variable | Tipo | Valor | Notas |
|---|---|---|---|
| `POSTGRES_USER` | env | `agroflow` | en `fly.toml` |
| `POSTGRES_DB` | env | `agroflow` | en `fly.toml` |
| `PGDATA` | env | `/var/lib/postgresql/data/pgdata` | en `fly.toml` |
| `POSTGRES_PASSWORD` | **secret** | aleatorio ≥ 32 chars | `fly secrets set` |

### 10.2 `agroflow-mqtt`

Sin env vars. Configuración por archivo. El `pwfile` (con la contraseña
hasheada del usuario `backend`) se copia dentro de la imagen al hacer
build (`COPY pwfile /mosquitto/config/pwfile`).

**Nota:** el `pwfile` NO se commitea al repo. Está en `.gitignore`. Solo
existe localmente y se regenera con `mosquitto_passwd` cuando hace
falta. Para rotar la contraseña: regenerar `pwfile`, `fly deploy`.

### 10.3 `agroflow-api`

#### Env vars (en `fly.toml` o `[env]`)

| Variable | Valor producción |
|---|---|
| `APP_ENV` | `prod` |
| `APP_LOG_LEVEL` | `INFO` |
| `PORT` | `8000` |
| `JWT_ACCESS_TTL_MINUTES` | `15` |
| `JWT_REFRESH_TTL_DAYS` | `30` |
| `TSDB_COMPRESSION_AFTER_DAYS` | `7` |
| `TSDB_RETENTION_DAYS` | `90` |
| `MQTT_PORT` | `1883` |
| `MQTT_USERNAME` | `backend` |

#### Secrets (vía `fly secrets set`)

| Secret | Generación |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://agroflow:<pgPass>@agroflow-db.internal:5432/agroflow` |
| `JWT_SECRET` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `MQTT_HOST` | `agroflow-mqtt.internal` |
| `MQTT_PASSWORD` | el mismo del usuario backend en mosquitto pwfile |
| `MQTT_CLIENT_ID` | `agroflow-backend-prod` |
| `APP_CORS_ORIGINS` | `https://app.agroflow.com,http://localhost:8081` |

### 10.4 Rotación de secrets

Plan de rotación recomendado:

| Secret | Frecuencia | Procedimiento |
|---|---|---|
| `JWT_SECRET` | cada 90 días o tras incidente | regenerar + `fly secrets set` → invalida tokens existentes |
| `POSTGRES_PASSWORD` | cada 180 días | `ALTER USER` en DB + `fly secrets set` en backend + redeploy |
| `MQTT_PASSWORD` | cada 180 días | regenerar `pwfile`, redeploy mqtt + `fly secrets set` en backend |

---

## 11. Migraciones de base de datos

### 11.1 Estrategia

Las migraciones de Alembic corren como `release_command` en el `fly.toml`
del backend:

```toml
[deploy]
  release_command = "alembic upgrade head"
```

Esto significa:

- En cada `fly deploy`, Fly arranca una máquina temporal con la nueva
  imagen.
- Esa máquina corre `alembic upgrade head` contra la DB.
- Si **OK**: Fly levanta las VMs nuevas, hace rolling update, mata las
  viejas.
- Si **falla**: Fly aborta el deploy. La versión anterior queda activa.
  La DB puede haber quedado en un estado parcial (migración a medias) —
  hay que arreglarlo a mano (sección 11.4).

### 11.2 Buenas prácticas para migraciones

- **Idempotentes**: usar `IF NOT EXISTS`, `IF EXISTS` en SQL crudo.
- **Backwards-compatible cuando se pueda**: agregar columnas nullable
  o con default; nunca cambiar tipo o borrar columna en un solo deploy
  (hacerlo en dos: una agrega/migra datos, otra borra la vieja).
- **Sin operaciones que bloqueen tabla por horas**: para tablas grandes,
  usar `CREATE INDEX CONCURRENTLY`, batches en backfills.
- **Tests**: cada migración nueva debe correr en CI antes de mergear.

### 11.3 Aplicar manualmente (debug)

Si querés correr migraciones manualmente sin un deploy:

```powershell
# Túnel a la DB
fly proxy 5432 -a agroflow-db

# En OTRA terminal:
$env:DATABASE_URL = "postgresql+asyncpg://agroflow:<pgPass>@localhost:5432/agroflow"
alembic upgrade head
```

### 11.4 Recuperarse de migración fallida

Si un deploy falla en el `release_command`:

1. **No reintentar deploy ciegamente.** Primero entender qué falló.
2. Ver logs: `fly logs -a agroflow-api | Select-String -Pattern "alembic|ERROR"`
3. Conectarse a la DB: `fly proxy 5432 -a agroflow-db`, en otra
   terminal `psql -h localhost -U agroflow agroflow`.
4. Ver versión actual: `SELECT * FROM alembic_version;`
5. Decisión:
   - Si la migración llegó hasta cierto punto: revertir manualmente
     con `alembic downgrade <prev>` o rollback de SQL.
   - Si la versión está coherente pero el código asume otra cosa:
     arreglar el código y redeploy.

---

## 12. Dominio propio + DNS

`*.fly.dev` es gratis y suficiente para empezar. Cuando quieras tu propio
dominio (ej. `api.agroflow.com`):

### 12.1 Agregar el dominio en Fly

```powershell
fly certs add api.agroflow.com -a agroflow-api
fly certs show api.agroflow.com -a agroflow-api
```

Esto te muestra los registros DNS que tenés que crear en tu registrar
(GoDaddy, Cloudflare, Namecheap, etc.):

- Un registro `A` apuntando a la IPv4 de tu app.
- Un registro `AAAA` apuntando a la IPv6.
- (Opcional) Un `CNAME` desde `_acme-challenge.api.agroflow.com` al
  validador de Fly para emisión de certificado.

### 12.2 Esperar propagación

```powershell
fly certs check api.agroflow.com -a agroflow-api
```

Te dice si el DNS ya propagó y el certificado se emitió. Suele tardar
5-30 minutos.

### 12.3 Verificar

```powershell
curl https://api.agroflow.com/health
```

Debe responder igual que `https://agroflow-api.fly.dev/health`.

---

## 13. TLS para MQTT

Por defecto, Mosquitto en puerto 1883 va sin cifrado. Para producción
real con datos en internet abierto, **hay que activar TLS** en el puerto
8883.

### 13.1 Opciones

| Opción | Pros | Contras |
|---|---|---|
| Let's Encrypt + DNS challenge | Gratis, automatizable | Requiere certbot + renovación |
| Certificado de Fly (handshake en proxy) | Cero config | Solo HTTPS, no MQTT puro |
| Certificado autofirmado | Trivial | Cada device tiene que confiar en el CA — operacionalmente molesto |

### 13.2 Recomendación

Para MQTT productivo, usar Let's Encrypt con DNS challenge (mediante
`certbot` corriendo en un sidecar dentro del app de Mosquitto, o como
parte del Dockerfile usando `--manual --preferred-challenges dns`).

**Plan:** este paso se documenta en `docs/fly-mqtt-tls.md` (a generar)
cuando vayamos a producción real con sensores fuera de la oficina.

### 13.3 Mientras tanto

En MVP / prototipo:
- Devices conectados solo desde la red local (no internet).
- Si están en internet pero son de confianza: aceptar el riesgo durante
  la fase piloto.
- **No** usar 1883 en producción real con dispositivos en manos de
  usuarios finales.

---

## 14. Mosquitto dynsec (provisioning real)

Hoy las credenciales que el backend genera al hacer `POST /v1/devices/claim`
**no se registran en el broker**. Esto significa que un device físico no
puede conectarse con `dev_xxx`. Tiene que usar el usuario `backend` (que
es del admin del servidor).

Para producción real con sensores autónomos, hay que integrar el
**dynamic security plugin** de Mosquitto.

### 14.1 Cómo funciona

Dynsec expone un control plane MQTT (topic `$CONTROL/dynamic-security/v1`)
donde el backend puede:
- Crear usuarios.
- Asignar ACLs (qué topics puede leer/publicar cada usuario).
- Eliminar usuarios.

### 14.2 Plan de integración

1. Activar el plugin en `mosquitto.conf`:
   ```
   plugin /usr/lib/mosquitto_dynamic_security.so
   plugin_opt_config_file /mosquitto/data/dynsec.json
   ```
2. Inicializar `dynsec.json` con admin role.
3. En el backend, al hacer `claim`:
   - Publicar mensaje a `$CONTROL/...` para crear usuario `dev_xxx`
     con su password.
   - Asignar ACLs:
     - `agroflow/<org>/<farm>/<zone>/<sensor>/reading` → publish
     - `agroflow/<org>/<farm>/<zone>/<act>/command` → subscribe
4. Si el device se elimina (futuro endpoint DELETE), también remover
   del broker.

### 14.3 Estimación

Trabajo: 2-3 días dev + tests + verificación E2E.

Prioridad: **alta antes de salir a producción real**, pero **no
bloqueante** para el primer deploy con datos de prueba.

---

## 15. Monitoreo y alertas

### 15.1 Logs

Fly recoge `stdout/stderr` y los muestra en el dashboard y CLI:

```powershell
# En vivo
fly logs -a agroflow-api

# Últimos N (sin --no-tail)
fly logs -a agroflow-api --max-recent 200
```

El backend usa `structlog` que emite JSON. Eso permite parsear los logs
fácil en herramientas externas.

### 15.2 Exportar a Grafana Cloud / Logtail / Datadog

Cuando crezca la operación, conectar los logs de Fly a un agregador
externo. Pasos resumidos (para Grafana Cloud, ejemplo):

1. Crear cuenta gratis en https://grafana.com/.
2. Activar "Logs" en tu stack.
3. En Fly: `fly secrets set LOG_DRAIN_URL=https://logs-prod-XX.grafana.net/api/...`
4. Configurar un log shipper (Fly tiene integraciones nativas con
   Logtail y Sentry; para Grafana hay que usar el drain genérico).

### 15.3 Métricas Prometheus

Endpoint `/metrics` ya expuesto. Para visualizarlas:

#### Opción A: Grafana Cloud (gratis)

1. Cuenta Grafana Cloud.
2. En su panel: "Add data source" → Prometheus.
3. URL: `https://agroflow-api.fly.dev/metrics`.
4. Scrape interval: 30s.
5. Importar dashboards de FastAPI / Python.

#### Opción B: self-hosted

Levantar un Prometheus + Grafana como otro app de Fly. Más
complejidad y costo. Solo justifica para volúmenes grandes.

### 15.4 Alertas

Métricas a alertar (cuando estén importadas a Grafana):

| Alerta | Condición | Severidad |
|---|---|---|
| API caída | `up{job="agroflow-api"} == 0` por > 1 min | critical |
| DB caída | `agroflow_health_db == 0` por > 30 s | critical |
| Mosquitto desconectado | `agroflow_mqtt_subscriber_connected == 0` por > 1 min | high |
| Errores 5xx | `rate(agroflow_http_requests_total{status=~"5.."}[5m]) > 0.05` | high |
| Latencia p95 | `histogram_quantile(0.95, agroflow_http_request_duration_seconds) > 1` | medium |
| Comandos failing | `rate(agroflow_commands_total{status="failed"}[10m]) > 0.1` | medium |

---

## 16. Backups y recuperación

Fly **no hace backups automáticos** de los volúmenes. Hay que armarlos.

### 16.1 Estrategia recomendada

Backup diario de la DB completa a un bucket S3-compatible (Cloudflare
R2 tiene 10 GB gratis, perfecto para empezar).

### 16.2 Implementación

Crear un nuevo app `agroflow-backup` que corra un cron diario:

```dockerfile
FROM python:3.11-slim
RUN apt-get update && apt-get install -y postgresql-client awscli && \
    rm -rf /var/lib/apt/lists/*
COPY backup.sh /backup.sh
RUN chmod +x /backup.sh
CMD ["/backup.sh"]
```

`backup.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
TS=$(date -u +%Y%m%dT%H%M%SZ)
pg_dump -Fc -h agroflow-db.internal -U agroflow agroflow > /tmp/backup_$TS.dump
aws s3 cp /tmp/backup_$TS.dump s3://agroflow-backups/db/backup_$TS.dump \
  --endpoint-url https://<account>.r2.cloudflarestorage.com
echo "Backup OK: $TS"
```

Ejecutar con cron en Fly (usando `cron` como entrypoint, o un scheduler
externo como GitHub Actions disparando `fly machine run` diariamente).

### 16.3 Restore

```powershell
# Bajar el dump más reciente
aws s3 cp s3://agroflow-backups/db/backup_LATEST.dump ./backup.dump

# Túnel a la DB
fly proxy 5432 -a agroflow-db

# En otra terminal
pg_restore -h localhost -U agroflow -d agroflow --clean --if-exists ./backup.dump
```

### 16.4 Política de retención

- Daily backups: mantener 30 días.
- Weekly snapshots: mantener 12 semanas.
- Monthly: mantener 12 meses.

Total estimado: ~60-100 dumps. Con compresión `-Fc`, cada uno < 100 MB
en los primeros meses.

---

## 17. CI/CD con GitHub Actions

### 17.1 Pipeline básico

`.github/workflows/deploy.yml`:

```yaml
name: Deploy to Fly.io
on:
  push:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - run: pip install -e ".[dev]"
      - run: pytest tests/ -v

  deploy:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: superfly/flyctl-actions/setup-flyctl@master
      - run: flyctl deploy --remote-only --config deploy/fly/api/fly.toml
        env:
          FLY_API_TOKEN: ${{ secrets.FLY_API_TOKEN }}
```

### 17.2 Token de Fly para CI

```powershell
fly tokens create deploy -a agroflow-api
# Copiá el token y guardalo en GitHub: Settings → Secrets → New repository secret
# Name: FLY_API_TOKEN, Value: <token>
```

### 17.3 Resultado

Cada push a `main` que pase los tests dispara un deploy automático del
backend. La DB y Mosquitto se despliegan a mano (raramente cambian).

---

## 18. Operación día-a-día

### 18.1 Comandos esenciales

```powershell
# Ver estado de todas las apps
fly apps list

# Logs en vivo de la API
fly logs -a agroflow-api

# Reiniciar una app
fly apps restart agroflow-api

# Conectarse por SSH a la VM del backend (debugging)
fly ssh console -a agroflow-api

# Listar secrets configurados
fly secrets list -a agroflow-api

# Cambiar un secret (forza redeploy automático)
fly secrets set JWT_SECRET="<nuevo>" -a agroflow-api

# Conectarse a la DB por psql tunneleado
fly proxy 5432 -a agroflow-db
# En otra terminal: psql -h localhost -U agroflow agroflow

# Ver máquinas (VMs) corriendo
fly machines list -a agroflow-api

# Escalar memoria (cuando salgamos del free tier)
fly scale memory 512 -a agroflow-db

# Escalar cantidad de VMs (redundancia o multi-region)
fly scale count 2 -a agroflow-api

# Rollback al deploy anterior
fly releases list -a agroflow-api
fly deploy --image registry.fly.io/agroflow-api:deployment-<id>
```

### 18.2 Flujo de un cambio de código

1. Branch local: `git checkout -b feature/xxx`.
2. Cambios + tests locales con `pytest`.
3. Push: `git push origin feature/xxx`.
4. Pull request a `main`.
5. CI corre tests.
6. Merge a `main`.
7. GitHub Actions hace deploy automático.
8. Verificar logs en Fly + healthcheck.

### 18.3 Flujo de un hotfix

1. `git checkout main && git pull`.
2. Arreglar.
3. `git push origin main` (con commit message claro tipo `hotfix: ...`).
4. CI + deploy automático (toma ~3 min en total).
5. Si urgente y CI tarda: `fly deploy -c deploy/fly/api/fly.toml` desde
   local (saltea CI). NO recomendado pero a veces necesario.

---

## 19. Troubleshooting

### Síntoma: `fly deploy` falla con error de build

**Causa probable:** Dockerfile tiene un error o falta una dep.

**Diagnóstico:**

```powershell
fly logs -a agroflow-api | Select-String "ERROR|error"
```

**Solución:** ejecutar `docker build .` localmente para reproducir.

---

### Síntoma: deploy OK pero `/health` devuelve `{"db": false}`

**Causa probable:** el backend no puede conectarse a la DB.

**Diagnóstico:**

```powershell
fly logs -a agroflow-api | Select-String "db_connection_failed"
```

Posibles causas:
1. `DATABASE_URL` mal seteada (revisar `fly secrets list -a agroflow-api`).
2. La DB no está corriendo (`fly status -a agroflow-db`).
3. La red privada tarda en propagar (esperá 60 s, reintentá).

---

### Síntoma: `release_command` (alembic) falla

**Causa probable:** migración con error de SQL o conflicto con datos
existentes.

**Diagnóstico:**

```powershell
fly logs -a agroflow-api | Select-String "alembic|FAIL"
```

**Solución:** ver sección 11.4.

---

### Síntoma: el frontend no puede llamar al backend (CORS error)

**Causa probable:** `APP_CORS_ORIGINS` no incluye el dominio del frontend.

**Solución:**

```powershell
fly secrets set APP_CORS_ORIGINS="https://app.agroflow.com,http://localhost:8081" -a agroflow-api
```

---

### Síntoma: `mosquitto_pub` da "Connection refused"

**Causa probable:** el puerto 1883 no está expuesto, o el broker no
arrancó.

**Diagnóstico:**

```powershell
fly status -a agroflow-mqtt
fly logs -a agroflow-mqtt
```

Si el broker corre pero rechaza: revisar que `pwfile` esté en la imagen
(`fly ssh console -a agroflow-mqtt`, luego `ls -la /mosquitto/config/`).

---

### Síntoma: el backend tira `Out of memory` en logs

**Causa probable:** 256 MB es poco para la carga actual.

**Solución temporal:** reiniciar (`fly apps restart agroflow-api`).
**Solución real:** upgrade a 512 MB (`fly scale memory 512 -a agroflow-api`).
Costo: ~$2-3/mes.

---

### Síntoma: rate limit funcionando demasiado (usuarios legítimos bloqueados)

**Causa:** todos los usuarios salen por la misma IP (NAT corporativo,
mobile carrier).

**Solución:** subir los límites en `agroflow/modules/identity/router.py`
o cambiar la estrategia a token-bucket por user_id (no IP). Requiere
deploy.

---

## 20. Costos detallados

### 20.1 Tabla de precios Fly.io (mayo 2025)

| Recurso | Free tier | Costo después |
|---|---|---|
| `shared-cpu-1x` 256 MB | 3 VMs incluidas | ~$1.94/mes c/u |
| `shared-cpu-1x` 512 MB | — | ~$3.89/mes |
| `shared-cpu-1x` 1 GB | — | ~$5.70/mes |
| `shared-cpu-2x` 4 GB | — | ~$22.78/mes |
| Volumen persistente | 3 GB total free | $0.15/GB/mes |
| Tráfico saliente NA/EU | 100 GB free | $0.02/GB |
| Tráfico saliente otras regiones | 30 GB free | $0.04-0.12/GB |
| Backups Postgres managed | — | $0.20/GB/mes |
| IPv4 dedicada | — | $2/mes |

### 20.2 Escenarios

#### Escenario A: MVP / prototipos

- 3 VMs free, 3 GB volumen, < 10 GB tráfico/mes.
- **Costo: $0/mes**.

#### Escenario B: 30 sensores activos, 1 piloto

- 3 VMs free pero DB sube a 512 MB → $2/mes.
- Volumen: 3 GB (sigue free).
- Tráfico: ~30 GB/mes (sigue free).
- **Costo: ~$2/mes**.

#### Escenario C: 200 sensores, frontend mobile activo

- DB a 1 GB: $5.70.
- Backend a 512 MB + 2 instancias: $7.78.
- Mosquitto a 512 MB: $3.89.
- Volumen total 6 GB (3 free + 3 extra): $0.45.
- Tráfico: 200 GB/mes → 100 free + 100 extra → $2.
- IPv4 dedicada para DNS: $2.
- **Costo: ~$22/mes**.

#### Escenario D: Producción seria, 2000 sensores, multi-region

- DB en máquina dedicada 4 GB + replica: ~$50.
- Backend con 3 instancias multi-region: ~$10.
- Mosquitto con cluster (2 nodos): ~$8.
- Backups (managed Postgres external recomendado).
- **Costo: $80-150/mes**.

A partir de Escenario D conviene reevaluar mover DB a Timescale Cloud,
Mosquitto a HiveMQ Cloud, y dejar solo backend en Fly.

---

## 21. Estrategia de escalado

### 21.1 Triggers para escalar

Estos son los KPIs que hay que mirar para saber cuándo upgradear:

| KPI | Threshold | Acción |
|---|---|---|
| RAM usada > 80% por 5 min | crítico | upgrade memoria |
| CPU > 80% por 10 min | sostenido | upgrade vCPU o más instancias |
| Latencia p95 > 500 ms | sostenido | más instancias |
| Errores 5xx > 1% | crítico | investigar logs, posiblemente rollback |
| Disk usage > 70% | sostenido | crecer volumen |
| Connection pool exhausted | crítico | aumentar `pool_size` en backend |

### 21.2 Escalado vertical (más recursos por VM)

```powershell
fly scale memory 512 -a agroflow-api
fly scale vm shared-cpu-2x -a agroflow-api
```

### 21.3 Escalado horizontal (más VMs)

```powershell
fly scale count 2 -a agroflow-api  # 2 réplicas
fly scale count 2 --region gru,scl -a agroflow-api  # 1 en cada region
```

Cuidado con el backend stateful (subscriber MQTT): si hay 2 réplicas, las
dos van a procesar todos los mensajes (porque cada una se suscribe a `#`).
Solución: hacer el subscriber stateless y particionar por hash de
sensor_id, o mover el subscriber a un app único separado del API HTTP.

### 21.4 Crecer volumen

```powershell
fly volumes extend <vol_id> --size 5 -a agroflow-db
```

(Solo crece, no encoge. Reversible solo recreando el volumen.)

---

## 22. Seguridad y hardening

Checklist de producción (más allá de lo que ya está implementado en
Fase 5):

- [ ] `JWT_SECRET` de ≥ 48 bytes urlsafe, único por entorno.
- [ ] `POSTGRES_PASSWORD` de ≥ 32 chars, único por entorno.
- [ ] `MQTT_PASSWORD` de ≥ 32 chars, único por entorno.
- [ ] Rotación de secrets cada 90-180 días.
- [ ] HTTPS obligatorio en backend (`force_https = true` en `fly.toml`).
- [ ] CORS restringido al dominio del frontend (no `*`).
- [ ] Rate limit activo en auth y claim.
- [ ] Security headers (`SecurityHeadersMiddleware` activo).
- [ ] DB no expuesta a internet (sin `[[services.ports]]` público).
- [ ] Mosquitto con TLS para producción (pendiente, sección 13).
- [ ] Logs sin información sensible (passwords, tokens, payloads
      completos con PII).
- [ ] Backups cifrados en el bucket destino.
- [ ] Acceso a Fly dashboard con 2FA habilitado (Settings → Security).
- [ ] Audit log activo y revisable (`GET /v1/audit-logs`).
- [ ] Monitoreo de intentos de login fallidos (futuro: bloqueo de
      cuenta después de N intentos).
- [ ] Plan de respuesta a incidentes documentado.

---

## 23. Disaster recovery

### 23.1 RTO / RPO objetivos

| Métrica | Objetivo MVP | Objetivo producción |
|---|---|---|
| **RTO** (Recovery Time Objective) | 4 hs | 30 min |
| **RPO** (Recovery Point Objective) | 24 hs | 1 hs |

### 23.2 Escenarios y procedimientos

#### Escenario: backend caído

1. Verificar `fly status -a agroflow-api`.
2. Si la máquina está, reiniciar: `fly apps restart agroflow-api`.
3. Si la máquina no levanta: rollback al deploy anterior con
   `fly releases list` + `fly deploy --image <prev>`.
4. Si la imagen está corrupta: redeploy desde main con `fly deploy`.

#### Escenario: DB corrupta o borrada

1. Tomar el último backup de R2/S3 (sección 16).
2. Crear nuevo volumen: `fly volumes create agroflow_db_data_new`.
3. Apuntar app a nuevo volumen (editar `fly.toml` o swap interno).
4. Restaurar dump (sección 16.3).
5. Verificar coherencia: `psql ... -c "SELECT count(*) FROM users;"`.
6. Redeploy backend (que reconecte).

#### Escenario: región caída (gru down)

1. Fly notifica por email y dashboard.
2. Lanzar VMs en región secundaria (ej. `scl` o `mia`):
   `fly machine clone <machine_id> --region scl`.
3. Si la DB también cayó: restaurar desde backup en la nueva región.

#### Escenario: cuenta de Fly suspendida (improbable, pero...)

1. Tener un script de "evacuación" que exporte todo a backups
   externos (DB dumps + configs).
2. Re-deploy en otra plataforma (Render, Railway, DO) desde el repo.
3. Restaurar datos.

### 23.3 Ejercicio de DR

Una vez por trimestre: hacer un drill de restore en un app
"agroflow-db-staging" para confirmar que los backups son
recuperables. Documentar el tiempo que tardó.

---

## 24. Checklist de go-live

Antes de declarar "producción real":

### Pre-deploy

- [ ] Plan revisado por equipo.
- [ ] Cuenta Fly con tarjeta + 2FA.
- [ ] Región decidida.
- [ ] Passwords generados y guardados en password manager.
- [ ] Dominio reservado (si aplica).
- [ ] Backup target listo (bucket R2/S3 creado).

### Deploy

- [ ] Etapa 1 ✅
- [ ] Etapa 2 ✅
- [ ] Etapa 3 ✅
- [ ] Etapa 4 ✅
- [ ] Migración 0007 corrida.
- [ ] Tests E2E pasan contra producción.

### Post-deploy

- [ ] Dominio propio activo (si aplica).
- [ ] Certificado HTTPS válido.
- [ ] Logs accesibles y parseables.
- [ ] Métricas Prometheus accesibles.
- [ ] Grafana Cloud conectado (opcional).
- [ ] Backups corriendo (cron diario).
- [ ] CI/CD en GitHub Actions activo.
- [ ] Documentación de operación actualizada.
- [ ] Plan de respuesta a incidentes definido.

### Antes de exponer a usuarios finales

- [ ] TLS en Mosquitto (8883).
- [ ] Mosquitto dynsec integrado.
- [ ] Política de retención de logs.
- [ ] Política de privacidad publicada (si manejas PII).
- [ ] Términos de servicio publicados.
- [ ] Penetration test básico (OWASP ZAP, mínimo).

---

## 25. Estado actual

| Etapa | Estado | Fecha |
|---|---|---|
| Decisión de plataforma | ✅ Fly.io | 2026-05-21 |
| Etapa 1 — Cuenta + CLI | 🔄 en curso | — |
| Etapa 2 — Archivos de deploy | ⏳ pendiente | — |
| Etapa 3 — Deploy guiado | ⏳ pendiente | — |
| Etapa 4 — Verificación E2E | ⏳ pendiente | — |

### Decisiones pendientes

- [ ] Región primaria (`dfw` — decidido; ver `deploy/fly/README.md`).
- [ ] Dominio propio (opcional, postergable).
- [ ] Bucket para backups (R2 o S3).
- [ ] Quién recibe alertas de monitoreo.

---

## 26. Referencias

### Documentación oficial

- Fly.io docs: https://fly.io/docs/
- Fly.io free tier: https://fly.io/docs/about/pricing/#free-allowances
- Fly.io regions: https://fly.io/docs/reference/regions/
- TimescaleDB on Fly: https://fly.io/docs/postgres/getting-started/
  (aplicable también a TimescaleDB Docker)
- Mosquitto config: https://mosquitto.org/man/mosquitto-conf-5.html
- Mosquitto dynsec: https://mosquitto.org/documentation/dynamic-security/

### Tutoriales útiles

- Mark Bosma — "FastAPI + Postgres + Alembic on Fly.io"
- Fly.io blog — "Deploying MQTT brokers on Fly"
- TimescaleDB docs — "Production deployment best practices"

### Repos de referencia (proyectos similares open-source)

- `mosquitto-go-auth` (auth dinámica para Mosquitto)
- `mqtt-bench` (load testing del broker)

---

## Apéndice A — Comandos copy-paste para emergencias

```powershell
# Salud rápida
curl https://agroflow-api.fly.dev/health

# Logs del backend
fly logs -a agroflow-api

# Logs de la DB
fly logs -a agroflow-db

# Logs del broker
fly logs -a agroflow-mqtt

# Reiniciar todo
fly apps restart agroflow-api
fly apps restart agroflow-mqtt
fly apps restart agroflow-db

# Conexión rápida a DB
fly proxy 5432 -a agroflow-db
# En otra terminal: psql postgresql://agroflow:<pass>@localhost:5432/agroflow

# Ver release_command (migraciones) más reciente
fly releases -a agroflow-api
```

---

**Última actualización:** 2026-05-21
**Versión del documento:** 2.0
**Mantenido por:** Emanuel + asistente
