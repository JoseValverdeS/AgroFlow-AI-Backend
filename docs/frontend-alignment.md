# AgroFlow AI — Alineación Frontend ↔ Backend

> Documento puente entre [`frontend-context.md`](./frontend-context.md)
> y los documentos canónicos del backend
> ([`backend-blueprint.md`](./backend-blueprint.md),
> [`docs/hardware-spec.md`](./hardware-spec.md),
> [`docs/data-model-spec.md`](./data-model-spec.md)).
>
> **Objetivo**: resolver, de una vez, cada discrepancia entre lo que la
> app móvil ya espera y lo que el backend documenta. Después de leer
> este archivo, no debería quedar ambigüedad sobre nombres, tipos,
> severidades, endpoints ni shapes.
>
> **Regla de oro**: el blueprint manda en arquitectura (multi-tenancy,
> MQTT, TimescaleDB) y el frontend manda en taxonomía de dominio
> (severidades, categorías, métricas, comparadores). Cuando un punto no
> está cubierto por ninguno, este documento decide.

---

## Tabla de contenido

1. [Resumen ejecutivo de la alineación](#1-resumen-ejecutivo-de-la-alineación)
2. [Mapeo de nomenclatura (UI / TS / DB)](#2-mapeo-de-nomenclatura-ui--ts--db)
3. [Catálogo canónico de `sensor_types`](#3-catálogo-canónico-de-sensor_types)
4. [Severidades, categorías y comparadores](#4-severidades-categorías-y-comparadores)
5. [Roles de usuario](#5-roles-de-usuario)
6. [`Device.type` vs `Device.role`](#6-devicetype-vs-devicerole)
7. [`DeviceTemplate` (renombrado desde `device_models`)](#7-devicetemplate-renombrado-desde-device_models)
8. [Campos que faltan en `Zone`](#8-campos-que-faltan-en-zone)
9. [Tablas nuevas requeridas por el frontend](#9-tablas-nuevas-requeridas-por-el-frontend)
10. [Endpoints REST esperados (consolidado)](#10-endpoints-rest-esperados-consolidado)
11. [Realtime: contrato del envelope](#11-realtime-contrato-del-envelope)
12. [Comandos, idempotencia y trazabilidad](#12-comandos-idempotencia-y-trazabilidad)
13. [Plan de migraciones revisado](#13-plan-de-migraciones-revisado)
14. [Acciones concretas en los demás documentos](#14-acciones-concretas-en-los-demás-documentos)

---

## 1. Resumen ejecutivo de la alineación

El frontend (Expo + RN, 1306 líneas de tipos) **ya consumió** muchas
decisiones de dominio que el blueprint del backend había dejado
abiertas. Tomar la taxonomía del frontend como verdad cuesta menos que
forzar a la UI a re-tiparlo todo. Lo que cambia respecto a lo que ya
escribí:

- **La tabla `fields` se renombró a `farms`** (clase SQLAlchemy `Farm`,
  URL `/v1/farms`, columna `zones.farm_id`). Un solo nombre en DB, URL,
  TS frontend y UI. Migración inicial `0001_initial_schema.py` ya
  actualizada.
- **`User.role` ahora acepta `'agronomist'`** además de `'owner' |
  'admin' | 'operator' | 'viewer'`. La migración inicial ya lleva el
  CHECK constraint actualizado.

- El catálogo `sensor_types` adopta los códigos del frontend
  (`air_temperature`, `humidity`, `soil_moisture`, etc.) y se extiende
  con lo que pide el hardware (BME280 da `pressure`, no en frontend; Pi
  da telemetría de sistema; AI Camera da `vision_event`).
- `device_models` se renombra a **`device_templates`** para que la URL
  pública (`/v1/device-templates`) y el tipo TS (`DeviceTemplate`)
  coincidan.
- Se añade `Device.role` (función operativa: `sensors`, `irrigation`,
  `camera`...) **además** de `Device.type` (clase de hardware: `pi`,
  `mcu`, `gateway`).
- `AlertSeverity` adopta `info | warning | critical` (frontend gana
  sobre el `low | med | high | critical` del blueprint).
- `Zone` necesita columnas nuevas: `thresholds_json`, `planting_date`,
  `plant_count`, `crop_variety`, `status`, `dimensions_json`.
- Se añaden tablas: `harvest_cycles`, `harvests`, `device_templates`
  (deuda que el blueprint no contemplaba).
- Se añade el contrato realtime con envelope `RealtimeEvent<T>` y se
  define que el transporte es **MQTT-over-WebSocket** (puerto 9001 ya
  expuesto en `docker-compose.yml`) para telemetría/alertas, y
  WebSocket dedicado o long-poll de comandos como fallback.

---

## 2. Mapeo de nomenclatura (UI / TS / DB)

El frontend ya usa un mapper en la capa `*Api.ts` y el blueprint lo
permite explícitamente. La regla operativa: **DB y rutas REST hablan
el lenguaje del blueprint**; el frontend traduce en `farmsApi.ts`,
`zonesApi.ts`, etc.

| Concepto humano | UI (es-ES) | Frontend TS | URL pública | Tabla DB |
|---|---|---|---|---|
| Tenant raíz | Organización | `Organization` | `/v1/orgs/*` | `organizations` |
| Finca | Finca | `Farm` | `/v1/farms` | `farms` |
| Parcela | Parcela | `Zone` | `/v1/zones` (anidado a farms) | `zones` |
| Nodo físico | Dispositivo / nodo | `Device` | `/v1/devices` | `devices` |
| Plantilla de hardware | Plantilla de nodo | `DeviceTemplate` | `/v1/device-templates` | `device_templates` |
| Sensor lógico | Sensor | `Sensor` (parte de Device) | `/v1/sensors` | `sensors` |
| Actuador lógico | Actuador / control | `Actuator` (parte de Device) | `/v1/actuators` | `actuators` |
| Comando | Comando | `Command` | `/v1/commands/*` | `commands` |
| Regla | Regla | `AlertRule` / `Rule` | `/v1/alert-rules` | `rules` (kind ∈ `alert`,`irrigation`) |
| Alerta | Alerta | `Alert` | `/v1/alerts` | `alerts` |
| Ciclo de cosecha | Ciclo | `HarvestCycle` | `/v1/cycles` | `harvest_cycles` (nueva) |
| Cosecha registrada | Cosecha | `Harvest` | `/v1/harvests` | `harvests` (nueva) |
| Lectura de telemetría | Lectura | `SensorReading` | `/v1/telemetry/*` | `telemetry_readings` (hypertable) |
| Stream de cámara | Cámara | `CameraStream` | `/v1/cameras/*` | `camera_streams` (nueva, opcional) |

**Notas:**

- Los nombres `Farm` (frontend) ↔ `field` (backend) **no se reconcilian
  en DB**; el frontend ya tiene mapper en `farmsApi.ts`. Aceptado.
- Los nombres `Zone` (frontend) ↔ `zone` (backend) coinciden. La UI
  presenta "Parcela" en español, pero la entidad técnica es `Zone`.
- `Sensor` y `Actuator` no son entidades de primer nivel en la UI —
  cuelgan de un `Device`. Los endpoints REST que la app espera están
  todos anidados a `Device` o a `Zone`.

---

## 3. Catálogo canónico de `sensor_types`

**Decisión.** Adopto los códigos exactos del frontend
(`src/types/sensor.ts → SensorMetric`) como el `code` natural del
catálogo, y extiendo con los que el hardware del proyecto produce y
el frontend no había tipado.

Tabla final (sobreescribe la propuesta inicial de
`data-model-spec.md §5`):

| `code` | `category` | `value_kind` | `unit_canonical` | `min` | `max` | Producido por |
|---|---|---|---|---|---|---|
| `soil_moisture` | soil | num | `%` | 0 | 100 | Sensor de humedad de suelo (futuro) |
| `soil_temperature` | soil | num | `°C` | -10 | 60 | Sensor de temperatura de suelo (futuro) |
| `air_temperature` | environmental | num | `°C` | -40 | 85 | **BME280** |
| `humidity` | environmental | num | `%RH` | 0 | 100 | **BME280** (humedad del aire) |
| `pressure` | environmental | num | `hPa` | 300 | 1100 | **BME280** |
| `ph` | soil | num | `pH` | 0 | 14 | Sonda pH (futuro) |
| `ec` | soil | num | `mS/cm` | 0 | 20 | Sonda EC (futuro) |
| `light_intensity` | environmental | num | `lux` | 0 | 200000 | LDR / BH1750 (futuro) |
| `vpd` | environmental | num | `kPa` | 0 | 10 | **Derivado** (T + HR) |
| `rainfall_24h` | environmental | num | `mm` | 0 | 500 | Pluviómetro (futuro) |
| `wind_speed` | environmental | num | `m/s` | 0 | 80 | Anemómetro (futuro) |
| `gdd_accumulated` | derived | num | `°C·day` | 0 | 10000 | **Derivado** (T media diaria) |
| `vision_event` | vision | json | `event` | — | — | **Raspberry Pi AI Camera (IMX500)** |
| `lora_link` | radio | json | `link` | — | — | **DX-LR02** (gateway) |
| `cpu_temp` | system | num | `°C` | -20 | 125 | Pi 5 / XIAO |
| `cpu_load` | system | num | `%` | 0 | 100 | Pi 5 |
| `mem_free` | system | num | `MiB` | 0 | 65536 | Pi 5 |
| `disk_free` | system | num | `MiB` | 0 | 16777216 | Pi 5 |
| `battery_v` | system | num | `V` | 0 | 5 | XIAO con LiPo |
| `rssi` | radio | num | `dBm` | -150 | 0 | Cualquier radio recv |

> **Por qué `humidity` en vez de `air_humidity`.** El frontend usa
> `humidity` plano para humedad ambiental. Mantener la paridad con la
> UI evita un mapper innecesario. Si en el futuro se añade humedad
> foliar, se llamará `leaf_wetness`. La humedad de **suelo** ya tiene
> nombre propio (`soil_moisture`).
>
> **Por qué `vpd` y `gdd_accumulated` son `derived`.** No los emite un
> sensor físico: los calcula un job del backend a partir de
> `air_temperature` y `humidity`. Se persisten en la misma hypertable
> y se muestran como cualquier otro sensor en la UI.

**Acción.** Reemplazar la tabla de seeds de
[`data-model-spec.md §5`](./data-model-spec.md#5-catálogo-de-tipos-de-sensor-sensor_types)
por esta. Ver §14 para los pasos.

---

## 4. Severidades, categorías y comparadores

### 4.1 `AlertSeverity`

**Decisión:** adoptar el set del frontend.

```text
'info' | 'warning' | 'critical'
```

Mapeo cuando se necesite serializar al esquema "blueprint legacy":

| Frontend | Blueprint legacy |
|---|---|
| `info` | `low` |
| `warning` | `med` |
| `critical` | `high` o `critical` (no diferenciamos) |

> Sólo el frontend lee severidades. El motor de reglas en el backend
> emite directamente `info | warning | critical`. El blueprint queda
> con una nota — ver §14.

### 4.2 `AlertCategory`

```text
'sensor' | 'irrigation' | 'camera' | 'system'
```

Donde:
- `sensor` — disparada por lectura fuera de threshold.
- `irrigation` — comando de riego fallido / tanque vacío / actuador en fault.
- `camera` — pérdida de stream, AI detection crítica (intruso, animal,
  daño visible).
- `system` — heartbeat perdido, batería baja, disco lleno, gateway LoRa
  caído.

### 4.3 `AlertRuleComparator`

```text
'below' | 'above' | 'out_of_range' | 'equals'
```

Semántica:
- `below`: dispara si `value < threshold`.
- `above`: dispara si `value > threshold`.
- `out_of_range`: dispara si `value < thresholdMin || value > thresholdMax`.
- `equals`: dispara si `value === threshold` (útil para enums numéricos).

### 4.4 `AlertStatus`

```text
'active' | 'acknowledged' | 'resolved' | 'snoozed'
```

Ciclo de vida exacto del frontend; el backend lo respeta y persiste en
`alerts.status`.

---

## 5. Roles de usuario

**Decisión:** unión de ambos sets.

```text
'owner' | 'admin' | 'agronomist' | 'operator' | 'viewer' | 'device'
```

- `owner`, `admin` — pueden cualquier cosa en su org. `owner` es uno
  por org (creador); `admin` ilimitados.
- `agronomist` — lee todo, escribe reglas, umbrales y planes de
  riego, **no** gestiona dispositivos ni usuarios.
- `operator` — opera comandos manuales, marca alertas como atendidas,
  registra cosechas. No edita umbrales ni reglas.
- `viewer` — solo lectura.
- `device` — **no humano**; rol especial para JWTs de dispositivos.
  Nunca aparece en la UI ni en `/v1/me`.

Matriz mínima de permisos (lo que el backend tiene que enforce):

| Acción | owner | admin | agronomist | operator | viewer |
|---|---|---|---|---|---|
| Leer dashboard / sensores / alertas | ✓ | ✓ | ✓ | ✓ | ✓ |
| Ack / resolve / snooze alerta | ✓ | ✓ | ✓ | ✓ | — |
| Comando manual de riego / actuador | ✓ | ✓ | — | ✓ | — |
| Crear / editar reglas | ✓ | ✓ | ✓ | — | — |
| Crear / editar parcelas (thresholds) | ✓ | ✓ | ✓ | — | — |
| Registrar cosechas / cerrar ciclo | ✓ | ✓ | ✓ | ✓ | — |
| Registrar / borrar devices | ✓ | ✓ | — | — | — |
| Editar usuarios / roles | ✓ | ✓ | — | — | — |

---

## 6. `Device.type` vs `Device.role`

El frontend distingue dos clasificaciones que **coexisten**:

- **`Device.type`** = qué clase de hardware es (lo que ya tiene el
  modelo actual): `pi | mcu | camera | gateway`.
- **`Device.role`** = qué función operativa cumple en la finca:
  `camera | sensors | irrigation | automation | backup | multipurpose`.

Un mismo XIAO ESP32-C3 (`type='mcu'`) puede tener `role='sensors'`
(con BME280 conectado) o `role='irrigation'` (con relé de bomba). Una
Raspberry Pi 5 (`type='pi'`) suele ser `role='multipurpose'` o
`role='camera'`.

**Acción en DB**: añadir columna `devices.role VARCHAR(20)` (NOT NULL,
default `'sensors'` para nodos sensor / `'multipurpose'` para Pi). Va
en la migración 0002 junto con `transport` y `meta_json` que ya
estaban planificadas (ver §13).

---

## 7. `DeviceTemplate` (renombrado desde `device_models`)

`data-model-spec.md §4` proponía una tabla `device_models`. El frontend
ya usa `DeviceTemplate` y la URL pública `/v1/device-templates`.
**Renombrar** a `device_templates` para evitar dos nombres para la
misma cosa.

Campos finales, alineando con el shape del frontend:

```sql
CREATE TABLE device_templates (
  id               uuid PRIMARY KEY,              -- UUIDv7
  org_id           uuid NULL REFERENCES organizations(id),
                                                  -- NULL = preset global
  vendor           varchar(64)  NOT NULL,
  model_code       varchar(64)  NOT NULL,
  display_name     varchar(120) NOT NULL,
  description      text         NULL,
  device_kind      varchar(16)  NOT NULL,         -- pi|mcu|camera|gateway
  hardware_json    jsonb        NOT NULL,         -- { boardModel, connectivity[], powerSource }
  peripherals_json jsonb        NOT NULL,         -- { cameras[], sensors[], actuators[] }
  suggested_roles  text[]       NOT NULL DEFAULT '{}',  -- elementos de Device.role
  sensor_blueprint jsonb        NULL,             -- default_sensors[] que se crean al registrar
  is_preset        boolean      NOT NULL DEFAULT false,
  is_active        boolean      NOT NULL DEFAULT true,
  created_at       timestamptz  NOT NULL DEFAULT now(),
  updated_at       timestamptz  NOT NULL DEFAULT now(),
  UNIQUE (vendor, model_code, org_id)
);
```

**Diferencias respecto a `device_models` original:**

1. **Nombre nuevo** (`device_templates`).
2. `org_id` es nullable: cuando `NULL`, es un **preset global**
   sembrado por migración (read-only para los clientes). Cuando tiene
   valor, es una plantilla custom de esa organización.
3. `hardware_json` y `peripherals_json` reemplazan al `default_meta`
   genérico. Son los shapes que el frontend ya tiene en
   `DeviceTemplate.hardware` y `DeviceTemplate.peripherals`.
4. `suggested_roles` es un array de `Device.role` candidatos.
5. Se mantiene `sensor_blueprint.default_sensors[]` (idea original)
   para crear los `Sensor` automáticamente al registrar un device.

**Presets a sembrar** (en una migración):

| `vendor` | `model_code` | `device_kind` | `suggested_roles` |
|---|---|---|---|
| Seeed | `xiao-esp32c3-bme280` | `mcu` | `{sensors}` |
| Seeed | `xiao-esp32c3-lora-bme280` | `mcu` | `{sensors}` |
| Seeed | `xiao-esp32c3-relay` | `mcu` | `{irrigation, automation}` |
| Raspberry Pi | `pi5-4gb` | `pi` | `{multipurpose, sensors}` |
| Raspberry Pi | `pi5-8gb` | `pi` | `{multipurpose}` |
| Raspberry Pi | `pi5-gateway-lora` | `gateway` | `{backup, multipurpose}` |
| Raspberry Pi | `pi5-ai-camera` | `pi` | `{camera}` |
| Raspberry Pi | `pi-ai-cam-imx500` | `camera` | `{camera}` |

**Acción en `data-model-spec.md`**: renombrar todas las referencias
de `device_models` a `device_templates` (§4 entera + tablas en §11).

---

## 8. Campos que faltan en `Zone`

El modelo `Zone` actual (`src/agroflow/modules/farms/models.py`) sólo
tiene `id, farm_id, name, crop_type, area_m2, notes`. El frontend
asume mucho más. **Acción**: añadir en una migración nueva (0007).

```sql
ALTER TABLE zones
  ADD COLUMN crop_variety       varchar(120) NULL,
  ADD COLUMN plant_count        integer      NULL CHECK (plant_count IS NULL OR plant_count >= 0),
  ADD COLUMN planting_date      date         NULL,
  ADD COLUMN status             varchar(16)  NOT NULL DEFAULT 'planning'
    CHECK (status IN ('planning','growing','harvesting','fallow')),
  ADD COLUMN dimensions_json    jsonb        NULL,
  ADD COLUMN thresholds_json    jsonb        NULL;
```

`dimensions_json` cumple el shape:

```jsonc
{
  "width_m":  20.5,
  "length_m": 35.0,
  "plant_spacing_m": 0.6
}
```

`thresholds_json` cumple el shape `ThresholdMap` del frontend:

```jsonc
{
  "soil_moisture": {
    "metric": "soil_moisture",
    "unit":   "%",
    "enabled": true,
    "criticalMin": 15, "idealMin": 30, "idealMax": 70, "criticalMax": 85
  },
  "air_temperature": { /* ... */ }
}
```

**Regla de oro de los thresholds:** se guardan tal cual los manda la
UI; el backend valida que `criticalMin ≤ idealMin ≤ idealMax ≤
criticalMax` (cuando esos campos vienen) y nada más. La validación de
"rangos agronómicos sensatos" la hace la UI con `cropProfiles.ts`.

---

## 9. Tablas nuevas requeridas por el frontend

Resumen de TODAS las tablas que el frontend asume y que no existen
hoy. Se añaden en migraciones específicas (ver §13).

| Tabla | Propósito | Migración |
|---|---|---|
| `device_templates` | Catálogo de hardware (renombre de `device_models`). | 0003 |
| `sensor_types` | Taxonomía de tipos de sensor. | 0003 |
| `provisioning_lots` | Lotes con claim_token para zero-touch. | 0004 |
| `harvest_cycles` | Ciclo productivo por zona. | 0008 |
| `harvests` | Cosecha registrada (con cantidad, costo, calidad). | 0008 |
| `camera_streams` | Catálogo de streams por zona, separado de `devices`. | 0009 |
| `user_preferences` | Sync de preferencias multi-dispositivo. | 0010 |

Esquemas mínimos de las nuevas:

```sql
-- harvest_cycles
CREATE TABLE harvest_cycles (
  id              uuid PRIMARY KEY,
  zone_id         uuid NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
  label           varchar(120) NOT NULL,
  started_at      timestamptz  NOT NULL,
  expected_end_at timestamptz  NULL,
  closed_at       timestamptz  NULL,
  status          varchar(16)  NOT NULL DEFAULT 'active'
    CHECK (status IN ('active','closed','aborted')),
  budgeted_cost   numeric(12,2) NULL,
  notes           text         NULL,
  created_at      timestamptz  NOT NULL DEFAULT now(),
  updated_at      timestamptz  NOT NULL DEFAULT now()
);

-- harvests
CREATE TABLE harvests (
  id              uuid PRIMARY KEY,
  zone_id         uuid NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
  cycle_id        uuid NULL REFERENCES harvest_cycles(id) ON DELETE SET NULL,
  harvested_at    timestamptz  NOT NULL,
  quantity        numeric(12,3) NOT NULL CHECK (quantity >= 0),
  unit            varchar(16)  NOT NULL
    CHECK (unit IN ('kg','lb','units','crates','tons')),
  unit_price      numeric(12,2) NULL,
  cost            numeric(12,2) NULL,
  quality_rating  smallint     NULL CHECK (quality_rating BETWEEN 1 AND 5),
  notes           text         NULL,
  created_at      timestamptz  NOT NULL DEFAULT now()
);

-- camera_streams
CREATE TABLE camera_streams (
  id              uuid PRIMARY KEY,
  zone_id         uuid NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
  device_id       uuid NULL REFERENCES devices(id) ON DELETE SET NULL,
  name            varchar(200) NOT NULL,
  protocol        varchar(16)  NOT NULL CHECK (protocol IN ('hls','webrtc')),
  source_url      text         NOT NULL,     -- URL interna (RTSP / WebRTC signaling)
  status          varchar(16)  NOT NULL DEFAULT 'unknown'
    CHECK (status IN ('online','offline','unknown')),
  last_frame_at   timestamptz  NULL,
  created_at      timestamptz  NOT NULL DEFAULT now(),
  updated_at      timestamptz  NOT NULL DEFAULT now()
);

-- user_preferences
CREATE TABLE user_preferences (
  user_id         uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  data_json       jsonb        NOT NULL DEFAULT '{}'::jsonb,
  updated_at      timestamptz  NOT NULL DEFAULT now()
);
```

---

## 10. Endpoints REST esperados (consolidado)

Lista exhaustiva de endpoints que la app móvil va a llamar. Cada uno
con prioridad para el roadmap del backend.

> Prioridad: **P0** = bloqueante para sacar la app de modo mock. **P1**
> = mejora la UX significativamente. **P2** = posterior al MVP.

### 10.1 Auth (P0)

| Verbo | Path | Cuerpo / response |
|---|---|---|
| POST | `/v1/auth/login` | `{email, password}` → `{access_token, refresh_token, user}` |
| POST | `/v1/auth/refresh` | `{refresh_token}` → `{access_token, refresh_token}` |
| POST | `/v1/auth/logout` | `{refresh_token?}` → `204` |
| GET  | `/v1/me` | → `User` |
| POST | `/v1/auth/password-reset` | `{email}` → `204` (no revelar existencia) |
| POST | `/v1/auth/register` | `{email,password,fullName?}` → tokens + user |

### 10.2 Fincas y parcelas (P0)

| Verbo | Path |
|---|---|
| GET | `/v1/farms` |
| POST | `/v1/farms` |
| PATCH | `/v1/farms/{id}` |
| DELETE | `/v1/farms/{id}` |
| GET | `/v1/farms/{id}/zones` |
| POST | `/v1/farms/{id}/zones` |
| PATCH | `/v1/zones/{id}` |
| DELETE | `/v1/zones/{id}` |
| GET | `/v1/zones/{id}/dashboard?range=24h` (P1) |

### 10.3 Devices y plantillas (P0)

| Verbo | Path |
|---|---|
| GET | `/v1/devices?fieldId=&zoneId=` |
| POST | `/v1/devices/register` |
| PATCH | `/v1/devices/{id}` |
| DELETE | `/v1/devices/{id}` |
| POST | `/v1/devices/{id}/rotate-credentials` |
| POST | `/v1/devices/{id}/adopt` (zero-touch) |
| POST | `/v1/devices/bulk-import` |
| POST | `/v1/devices/claim` (zero-touch firmware) |
| GET | `/v1/device-templates?include_presets=true` |
| POST | `/v1/device-templates` |
| PATCH | `/v1/device-templates/{id}` (solo no-preset) |
| DELETE | `/v1/device-templates/{id}` (solo no-preset) |

### 10.4 Sensores y telemetría (P0/P1)

| Verbo | Path | Prio |
|---|---|---|
| GET | `/v1/sensors?zoneId=&deviceId=` | P0 |
| GET | `/v1/telemetry/history?zone_id=&from=&to=&bucket=` | P0 |
| GET | `/v1/telemetry/latest?zone_id=` | P1 (último valor por sensor) |

`bucket` admitido: `raw | 1m | 5m | 1h | 1d`. La app usa
`24h→5m`, `7d→1h`, `30d→1d`.

### 10.5 Alertas y reglas (P0)

| Verbo | Path |
|---|---|
| GET | `/v1/alerts?farmId=&status=&severity=&category=` |
| POST | `/v1/alerts/{id}/ack` |
| POST | `/v1/alerts/{id}/resolve` |
| POST | `/v1/alerts/{id}/snooze` |
| POST | `/v1/alerts/{id}/reopen` |
| GET | `/v1/alert-rules?farmId=&parcelId=&source=` |
| POST | `/v1/alert-rules` (solo `source='user'`) |
| PATCH | `/v1/alert-rules/{id}` (`system` solo permite toggle) |
| DELETE | `/v1/alert-rules/{id}` (solo `source='user'`) |

### 10.6 Riego y comandos (P0)

| Verbo | Path |
|---|---|
| GET | `/v1/zones/{id}/irrigation-plans` |
| POST | `/v1/zones/{id}/irrigation-plans` |
| POST | `/v1/commands/irrigation/run` |
| POST | `/v1/commands/actuator` |

Todos los comandos aceptan header `Idempotency-Key`. Respuesta:
`CommandAck`.

### 10.7 Cámaras (P1)

| Verbo | Path |
|---|---|
| GET | `/v1/zones/{id}/camera-streams` |
| POST | `/v1/cameras/{id}/open` → `StreamHandle` (HLS firmado, `expiresAt`) |

### 10.8 Cosechas y ciclos (P1)

| Verbo | Path |
|---|---|
| GET, POST | `/v1/zones/{id}/cycles` |
| PATCH | `/v1/cycles/{id}` |
| GET, POST | `/v1/zones/{id}/harvests?cycleId=` |
| DELETE | `/v1/harvests/{id}` |
| GET | `/v1/zones/{id}/harvest-summary?cycleId=&from=&to=` |

### 10.9 Preferencias (P2)

| Verbo | Path |
|---|---|
| GET | `/v1/me/preferences` |
| PUT | `/v1/me/preferences` |

### 10.10 Cabeceras transversales (todos los endpoints)

- **Request → response**: el servidor responde `x-request-id` en cada
  respuesta. La UI lo muestra en pantallas de error y lo manda en
  reports.
- **Auth**: `Authorization: Bearer <jwt>` en todo menos `/v1/auth/login`,
  `/v1/auth/refresh`, `/v1/auth/register`, `/v1/auth/password-reset`.
- **Idempotencia**: `Idempotency-Key` opcional en GET/PATCH, **obligatorio
  en POST de comandos**. Si llega repetido, el servidor devuelve la
  misma respuesta sin duplicar efectos.
- **ETag / Cache-Control**: en listados de catálogo
  (`/v1/device-templates`, `/v1/sensor-types`), permite SWR en cliente.

### 10.11 Forma del cuerpo de error

```jsonc
{
  "error": {
    "code":      "auth.invalid_credentials",
    "message":   "Email o contraseña incorrectos.",
    "details":   { /* opcional */ },
    "requestId": "req_01H..."
  }
}
```

Códigos canónicos (lista no exhaustiva — extender conforme aparezcan):

| code | HTTP | UI lo mapea a |
|---|---|---|
| `auth.invalid_credentials` | 401 | `invalid_credentials` |
| `auth.email_taken` | 409 | `email_taken` |
| `auth.token_expired` | 401 | `unknown` (UI hace refresh) |
| `validation.field_required` | 422 | `validation` |
| `validation.field_invalid` | 422 | `validation` |
| `device.serial_in_use` | 409 | `conflict` |
| `device.hardware_uid_in_use` | 409 | `conflict` |
| `command.duration_out_of_range` | 422 | `validation` |
| `command.actuator_busy` | 409 | `conflict` |
| `permission.denied` | 403 | `auth` |
| `tenant.cross_org_access` | 403 | `auth` |

---

## 11. Realtime: contrato del envelope

El frontend espera `RealtimeEvent<T>`:

```ts
interface RealtimeEvent<T> {
  kind: 'insert' | 'update' | 'delete';
  table: string;   // 'alerts' | 'sensor_readings' | 'commands' | 'devices'
  row: T;
}
```

**Transporte primario**: MQTT-over-WebSocket (puerto 9001, ya expuesto
en `docker-compose.yml`). Tópicos de telemetría se mantienen como
están (alineados con blueprint §9.1). Para entidades CRUD (devices,
alertas, comandos), el backend publica al tópico:

```
agroflow/<orgId>/events/<entity>     QoS 1, no retain
```

con payload `{ kind, table, row }`. El cliente filtra por
`<orgId>` (ya está en su JWT) y por `<entity>` que le interesa.

**Transporte alternativo**: WebSocket dedicado en
`/v1/realtime?token=<jwt>` para clientes que no quieran hablar MQTT
directamente. Mismo payload, multiplexado por `entity`. Es **deuda
diferida** — primero MQTT-over-WS.

Tablas que el frontend espera por realtime:

| `table` | Cuándo se emite |
|---|---|
| `sensor_readings` | Cada lectura nueva (alto volumen — opcional, los clientes suelen consumir el tópico crudo `.../reading`). |
| `alerts` | `insert` al crear; `update` al ack/resolve/snooze; `delete` raro. |
| `commands` | `insert` al crear; `update` cuando cambia status (`dispatched`, `ack`, `failed`, `expired`). |
| `devices` | `update` cuando cambia `status` (`online ↔ offline`), o `lastSeenAt`. |
| `camera_streams` | `update` cuando cambia `status` o `last_frame_at`. |

---

## 12. Comandos, idempotencia y trazabilidad

El modelo `Command` actual ya soporta `idempotency_key`. Falta el
contrato HTTP. Definirlo así:

### 12.1 `POST /v1/commands/irrigation/run`

**Headers**:

```
Authorization: Bearer <jwt>
Idempotency-Key: <uuid v4 generado por la app>
Content-Type: application/json
```

**Body**:

```jsonc
{
  "zoneId":        "01H...",
  "mode":          "manual",      // 'manual' | 'automatic'
  "durationMinutes": 12,           // requerido en 'manual'
  "schedule":      null             // ISO si 'automatic' / 'scheduled'
}
```

**Response 202**:

```jsonc
{
  "commandId": "01H...",
  "status":    "pending",
  "timestamp": "2026-05-20T15:00:00Z"
}
```

**Realtime updates** posteriores via `RealtimeEvent<CommandAck>`:

- `status: 'accepted'` cuando el backend publica a MQTT.
- `status: 'executed'` cuando el actuador hace ack.
- `status: 'failed'` con `reason` si timeout o fault.

### 12.2 Validaciones que el backend debe re-aplicar

El frontend ya filtra (`IrrigationConstraints`), pero el backend
**no debe confiar**:

- `userCanIrrigateZone(user, zone)` (rol + tenant).
- `durationMinutes ∈ [zone.constraints.minValveDurationMin, zone.constraints.maxValveDurationMin]`.
- `tankLitersAvailable >= zone.expectedLiters` (si lo conoce).
- `actuator.current_state != 'fault'`.

Si falla cualquiera, responder `422` con `error.code` apropiado (ver
tabla §10.11).

---

## 13. Plan de migraciones revisado

Sobreescribe la lista de
[`data-model-spec.md §12`](./data-model-spec.md#12-plan-de-migraciones).

| Mig | Contenido | Riesgo |
|---|---|---|
| `0002_devices_transport_meta_role` | Añade `devices.transport`, `devices.meta_json`, **`devices.role`**. | Bajo |
| `0003_catalogs` | Crea `device_templates` y `sensor_types`. Seeds: templates + 20 sensor_types (§3). Añade `sensors.sensor_type_id` nullable. | Medio |
| `0004_hardware_uid_and_template` | Añade `devices.hardware_uid`, `devices.template_id`. UNIQUE `(org_id, serial)`. Drop UNIQUE global de `serial`. | Medio |
| `0005_telemetry_org_id_and_space_partition` | Añade `telemetry_readings.org_id`, backfill, hypertable con space partitioning. | Alto |
| `0006_org_data_region_retention` | Multi-región. | Bajo |
| `0007_zone_richer_fields` | Añade `crop_variety`, `plant_count`, `planting_date`, `status`, `dimensions_json`, `thresholds_json` en `zones`. | Bajo |
| `0008_harvest_cycles_and_harvests` | Crea `harvest_cycles`, `harvests`. | Bajo |
| `0009_camera_streams` | Crea `camera_streams`. | Bajo |
| `0010_user_preferences` | Crea `user_preferences`. | Bajo |
| `0011_user_role_agronomist` | Amplía CHECK constraint en `users.role` para incluir `agronomist` y `owner`. | Bajo |
| `0012_alert_severity_align` | Migra `alerts.severity` y `rules` para usar `info|warning|critical`. | Medio (backfill) |

Las migraciones aditivas se pueden meter en cualquier orden razonable.
La 0005 es la única con downtime significativo.

---

## 14. Acciones concretas en los demás documentos

Lo que cambia en los archivos ya escritos:

### 14.1 `docs/data-model-spec.md`

1. **§4 → renombrar `device_models` a `device_templates`** y actualizar
   los campos según §7 de este documento.
2. **§5 → reemplazar la tabla de seeds de `sensor_types`** por la de
   §3 (códigos `air_temperature`, `humidity`, `pressure`,
   `soil_moisture`, etc.).
3. **§7.1 → cambiar `temperature` → `air_temperature`** y
   `humidity` se mantiene (ojo: en backend es humedad ambiental, no de
   suelo).
4. **§7.2 → en la tabla de telemetría de Pi 5**, los códigos
   `cpu_temp`, `cpu_load`, `mem_free` ya están alineados.
5. **§7.3 (AI Camera)**: el `sensor_type` es `vision_event` (alineado).
6. **§11.1 → renombrar `device_models` a `device_templates`** en
   la tabla de "tablas nuevas".
7. **§12 → reemplazar el plan de migraciones** por el de §13 de este
   documento.

### 14.2 `docs/hardware-spec.md`

1. **§3.2 (BME280) → cambiar `sensor_type='temperature'` →
   `'air_temperature'`** en el ejemplo.
2. **§5 (mapeo)**: añadir columna `Device.role` además de `type`.
3. **§6.1 (payload XIAO+BME280)**: cambiar `"u": "°C"` etc. queda
   igual; lo único que cambia es el `sensor_type` del catálogo al que
   apunta el `sensor_id` del tópico.

### 14.3 `backend-blueprint.md`

Cambios sugeridos (no urgentes — se hacen cuando se toque ese doc):

- §10 (roles): añadir `agronomist` y `owner`.
- §11 (alertas): registrar que la severidad final es `info|warning|critical`.
- §6.3 (devices): mencionar que ahora hay `role` además de `type`.
- §14 (roadmap): añadir tablas nuevas (`device_templates`,
  `harvest_cycles`, `harvests`, `camera_streams`, `user_preferences`).

### 14.4 `frontend-context.md`

No se modifica. Es el doc de entrada del frontend; resolvemos sus
discrepancias en este archivo y en los otros tres, no editando el
contexto.

---

## Anexo A — Tabla maestra de discrepancias (resueltas)

| # | Tema | Frontend | Backend antes | **Resolución** |
|---|---|---|---|---|
| 1 | Severidad de alerta | `info\|warning\|critical` | `low\|med\|high\|critical` | **Adoptar frontend**. Mapeo bidireccional documentado. |
| 2 | Categoría de alerta | `sensor\|irrigation\|camera\|system` | (no definido) | **Adoptar frontend**. |
| 3 | Comparador de regla | `below\|above\|out_of_range\|equals` | (no definido) | **Adoptar frontend**. |
| 4 | Estado de alerta | `active\|acknowledged\|resolved\|snoozed` | (parcial) | **Adoptar frontend**. |
| 5 | Roles de usuario | `owner\|agronomist\|operator\|viewer` | `admin\|operator\|viewer\|device` | **Unión**: `owner,admin,agronomist,operator,viewer,device`. |
| 6 | Tipo vs rol de device | `Device.role` rico (6 valores) | `Device.type` (4 valores) | **Ambos coexisten** en columnas distintas. |
| 7 | Plantilla de hardware | `DeviceTemplate` | `device_models` (mi propuesta) | **Renombrar** a `device_templates`. |
| 8 | Códigos de métrica | `soil_moisture, air_temperature, humidity, ph, ec, vpd...` | `temperature, humidity, pressure...` | **Adoptar frontend** y extender con los del hardware. |
| 9 | Humedad ambiental | `humidity` | (yo había puesto igual) | OK. `humidity` = ambiente; `soil_moisture` = suelo. |
| 10 | Pressure | (no en frontend) | `pressure` (BME280) | **Añadir** al catálogo (hardware lo da). |
| 11 | VPD / GDD | métricas derivadas | (no estaban) | **Calcular en backend** y emitir como sensor. |
| 12 | Thresholds | `ThresholdMap` con 4 puntos | (no detallado) | **Añadir** `zones.thresholds_json`. |
| 13 | Zona | sólo `name, crop_type, area, notes` | (mismo) | **Extender** con `crop_variety, plant_count, planting_date, status, dimensions_json, thresholds_json`. |
| 14 | Cosechas | `Harvest, HarvestCycle` completos | (no existían) | **Nuevas tablas** `harvest_cycles`, `harvests`. |
| 15 | Cámaras | `CameraStream` con `protocol, url, status` | (no existían como tabla) | **Nueva tabla** `camera_streams` + endpoint `/open`. |
| 16 | Preferencias | store local + endpoints implícitos | (no existían) | **Nueva tabla** `user_preferences`. |
| 17 | Dashboard | `DashboardResponse` agregado | (no existía endpoint) | **Nuevo endpoint** `GET /v1/zones/{id}/dashboard`. |
| 18 | Realtime envelope | `RealtimeEvent<T>` con `kind, table, row` | MQTT crudo + sin envelope CRUD | **Añadir** tópico `agroflow/<org>/events/<entity>`. |
| 19 | Idempotencia | `Idempotency-Key` header | `idempotency_key` ya en `commands` | OK. **Obligatorio en POST de comandos**. |
| 20 | Request ID | `x-request-id` en error | (no estaba) | **Middleware** que lo genere y devuelva siempre. |
| 21 | HLS firmado | `StreamHandle` con `expiresAt` | (no detallado) | **Endpoint** `POST /v1/cameras/{id}/open`. |
| 22 | Reglas system | regenerar al cambiar thresholds | (parcial) | **Endpoint** `PATCH /v1/zones/{id}` regenera `rules.kind='alert'` con `source='system'`, preservando `enabled` user-toggled. |

---

## Anexo B — Esqueleto Pydantic completo (alineado)

Estos modelos viven en `src/agroflow/modules/*/schemas.py`. Sustituyen
a los borradores anteriores y respetan lo definido en este documento.

```python
# Severidad y categoría alineadas con el frontend
AlertSeverity = Literal['info', 'warning', 'critical']
AlertCategory = Literal['sensor', 'irrigation', 'camera', 'system']
AlertStatus   = Literal['active', 'acknowledged', 'resolved', 'snoozed']
AlertRuleComparator = Literal['below', 'above', 'out_of_range', 'equals']

# Roles
UserRole = Literal['owner', 'admin', 'agronomist', 'operator', 'viewer', 'device']

# Device
DeviceType = Literal['pi', 'mcu', 'camera', 'gateway']
DeviceRole = Literal['camera', 'sensors', 'irrigation', 'automation', 'backup', 'multipurpose']

# Sensor metrics canonical codes (subset; mantener sincronizado con sensor_types)
SensorMetricCode = Literal[
    'soil_moisture', 'soil_temperature',
    'air_temperature', 'humidity', 'pressure',
    'ph', 'ec', 'light_intensity', 'vpd',
    'rainfall_24h', 'wind_speed', 'gdd_accumulated',
    'vision_event', 'lora_link',
    'cpu_temp', 'cpu_load', 'mem_free', 'disk_free',
    'battery_v', 'rssi',
]
```

---

## Anexo C — Checklist de verificación pre-merge

Antes de cerrar un PR que toque cualquiera de los temas de arriba,
verificar:

- [ ] El nombre del campo coincide entre frontend (`src/types/*`),
      backend (`src/agroflow/modules/*/models.py`) y este documento.
- [ ] Si añadiste un `sensor_type`, está en la tabla §3.
- [ ] Si añadiste un endpoint, está en la lista §10.
- [ ] Si tocaste el cuerpo de un comando, sigue aceptando
      `Idempotency-Key`.
- [ ] Las migraciones nuevas están listadas en §13 con número
      correcto.
- [ ] Los códigos de error nuevos están en la tabla §10.11.

---

*Fin del documento de alineación.*
