# AgroFlow AI — Modelo de Datos, Identidad y Escalabilidad de Hardware

> Documento normativo. Complementa a
> [`hardware-spec.md`](./hardware-spec.md) y al
> [`backend-blueprint.md`](./backend-blueprint.md).
>
> **⚠️ Lectura obligatoria adicional**:
> [`frontend-alignment.md`](./frontend-alignment.md) resuelve
> discrepancias de nomenclatura con el frontend. Las tablas de seeds
> de §4 y §5 de **este** documento están actualizadas según
> `frontend-alignment.md §3` y `§7`; el plan de migraciones de §12
> está sustituido por el de `frontend-alignment.md §13`.
>
> - `hardware-spec.md` responde *“¿qué es cada pieza física?”*.
> - **Este documento responde tres preguntas distintas**:
>   1. **¿Qué datos exactos llegan al backend** desde cada pieza?
>   2. **¿Cómo identificamos a cada pieza** cuando hay N copias del mismo
>      modelo repartidas entre M fincas y K organizaciones?
>   3. **¿Cómo escala el sistema** cuando esas N pasan a ser 100 000?
>
> Su lectura es obligatoria antes de:
> - tocar los modelos `Device` / `Sensor` o sus migraciones,
> - escribir el endpoint `/v1/devices/register`,
> - diseñar el sub-tipo de hardware nuevo,
> - modificar el subscriber MQTT o la hypertable `telemetry_readings`.

---

## Tabla de contenidos

1. [El problema, en una frase](#1-el-problema-en-una-frase)
2. [Principios de diseño](#2-principios-de-diseño)
3. [Modelo conceptual de identidad](#3-modelo-conceptual-de-identidad)
4. [Catálogo de modelos de hardware (`device_templates`)](#4-catálogo-de-modelos-de-hardware-device_templates)
5. [Catálogo de tipos de sensor (`sensor_types`)](#5-catálogo-de-tipos-de-sensor-sensor_types)
6. [Identidad única por dispositivo](#6-identidad-única-por-dispositivo)
7. [Qué datos publica exactamente cada hardware](#7-qué-datos-publica-exactamente-cada-hardware)
   1. [XIAO ESP32-C3 + BME280 (nodo sensor)](#71-xiao-esp32-c3--bme280-nodo-sensor)
   2. [Raspberry Pi 5 (gateway o edge)](#72-raspberry-pi-5-gateway-o-edge)
   3. [Raspberry Pi AI Camera (IMX500)](#73-raspberry-pi-ai-camera-imx500)
   4. [DX-LR02 (LoRa ASR6601) — telemetría de radio](#74-dx-lr02-lora-asr6601--telemetría-de-radio)
   5. [Heartbeats y telemetría de salud (todos)](#75-heartbeats-y-telemetría-de-salud-todos)
8. [Validaciones Pydantic — contrato del backend](#8-validaciones-pydantic--contrato-del-backend)
9. [Provisioning a escala](#9-provisioning-a-escala)
10. [Escalabilidad multi-región](#10-escalabilidad-multi-región)
11. [Cambios al esquema de base de datos](#11-cambios-al-esquema-de-base-de-datos)
12. [Plan de migraciones](#12-plan-de-migraciones)
13. [Invariantes verificables (checklist)](#13-invariantes-verificables-checklist)
14. [Anexos](#14-anexos)

---

## 1. El problema, en una frase

> AgroFlow AI tiene que poder operar **el mismo modelo de hardware
> instalado N veces en M fincas dentro de K organizaciones distintas,
> sin que dos instancias colisionen jamás de identidad ni se mezclen
> sus datos**, y el backend tiene que recibir todo eso sin necesidad de
> redefinir nada cada vez que se monta una unidad nueva.

Concretamente: si una cooperativa compra 200 nodos XIAO ESP32-C3 con
BME280 y los reparte entre 12 fincas, el backend debe ser capaz de:

- aceptar las 200 lecturas distintas que llegan cada 5 minutos sin
  ambigüedad sobre qué nodo es cuál,
- saber a qué finca pertenece cada nodo (independientemente de que
  todos sean del mismo modelo),
- enrutar comandos sólo al nodo correcto y nunca a un nodo de otra
  finca, ni siquiera de la misma cooperativa,
- consultar el histórico de una sola finca sin tocar el de las otras
  (rendimiento y privacidad),
- soportar que dos nodos físicos distintos lleguen con el mismo
  número de serie impreso (errores de fábrica, lotes duplicados),
- poder crecer a 100 000 nodos sin reescribir el esquema.

---

## 2. Principios de diseño

Estos principios atraviesan todo el documento. Si una propuesta
contradice alguno, hay que justificar la excepción por escrito.

**P1. Identidad estable, no descriptiva.**
Cada entidad lleva una PK UUIDv7 inmutable. Los campos descriptivos
(nombre, modelo, etiqueta) pueden cambiar; el `id` nunca cambia.

**P2. Catálogos por separado del inventario.**
Lo que un modelo de hardware *es* (catálogo) se separa de lo que una
unidad concreta de ese modelo está *haciendo* (inventario). Esto se
materializa en `device_templates` y `sensor_types`. Sin esta separación,
añadir “BME680” en lugar de “BME280” obligaría a tocar código.

**P3. `org_id` en todas las llaves naturales.**
Ninguna restricción `UNIQUE` se aplica globalmente sobre campos que
el cliente controla (serial, nombre). Toda unicidad es **por
organización** o **por modelo + organización**. Excepción explícita:
`hardware_uid` (la MAC del chip) sí es global, porque es del fabricante.

**P4. Multi-tenancy en el transporte, no sólo en la DB.**
El `org_id` aparece en cada tópico MQTT, en cada ACL, en cada JWT y en
cada query. No se confía en filtrado a nivel de aplicación para evitar
fugas entre orgs.

**P5. Catálogo + payload, no hardcode.**
El subscriber MQTT no sabe lo que es un BME280. Sabe leer un payload
genérico y consultar el `sensor_type` para decidir si es una lectura
numérica, JSON o un evento. Añadir un sensor nuevo es **un INSERT en
`sensor_types`**, no un commit en Python.

**P6. Diseñar para 100 000 dispositivos, implementar para 1 000.**
La hypertable se crea con `space partitioning` por `org_id` desde el
día uno aunque arrancamos con 5 orgs. Cambiar de “solo time
partitioning” a “time + space” en caliente es doloroso.

---

## 3. Modelo conceptual de identidad

Cinco niveles, todos con PK UUIDv7. De arriba a abajo el universo se
estrecha; **el contexto de un nivel inferior siempre contiene al
superior**.

```
Organization (tenant raíz)
   └── Field (finca)
         └── Zone (zona dentro de la finca)
               └── Device (hardware físico: XIAO, Pi5, etc.)
                     └── Sensor / Actuator (función lógica del HW)
```

Reglas:

- Un `Device` siempre pertenece a una `Organization` (FK directa,
  desnormalizada para queries multi-tenant rápidas).
- Un `Device` puede no estar aún asignado a una `Zone` (recién
  registrado) — `Sensor.zone_id` es nullable, como ya define el
  modelo actual.
- Los **`sensor_id` son globales y únicos** (UUIDv7), no necesitan
  prefijarse por organización. La privacidad la garantiza el filtro
  por `org_id` en cada query y en cada tópico MQTT.

Mapeo entre el modelo de identidad y el esquema actual:

| Concepto | Tabla actual | Identificador |
|---|---|---|
| Organización (tenant) | `organizations` | `id` UUIDv7 |
| Finca | `farms` | `id` UUIDv7 (FK a `organizations`) |
| Parcela | `zones` | `id` UUIDv7 (FK a `farms`) |
| Pieza física | `devices` | `id` UUIDv7 (FK a `organizations`) |
| Sensor lógico | `sensors` | `id` UUIDv7 (FK a `devices`, FK a `zones` opcional) |
| Actuador | `actuators` | `id` UUIDv7 (FK a `devices`, FK a `zones` opcional) |

Esto **ya funciona hoy**. Lo que falta es: (a) un catálogo encima de
`devices` para no improvisar tipos, (b) un catálogo encima de
`sensors` para no improvisar `sensor_type`, y (c) un identificador de
hardware estable que sobreviva a re-flasheos.

---

## 4. Catálogo de modelos de hardware (`device_templates`)

> **Renombre**: la tabla original se llamaba `device_models`. El
> frontend ya tiene un tipo TS `DeviceTemplate` y consume el endpoint
> `/v1/device-templates`. Para que DB, URL y TS coincidan, **la tabla
> se llama `device_templates`**. Ver
> [`frontend-alignment.md §7`](./frontend-alignment.md#7-devicetemplate-renombrado-desde-device_models).

**Tabla nueva.** Lista de las plantillas de hardware soportadas por el
sistema. Cada `Device` apunta a una plantilla. Esto convierte el
catálogo de hardware en datos, no en código.

```sql
CREATE TABLE device_templates (
  id               uuid PRIMARY KEY,                -- UUIDv7
  org_id           uuid NULL REFERENCES organizations(id),
                                                    -- NULL = preset global (read-only)
  vendor           varchar(64)  NOT NULL,           -- 'Seeed', 'Raspberry Pi', 'Bosch'
  model_code       varchar(64)  NOT NULL,           -- 'xiao-esp32c3-bme280', 'pi5-4gb', ...
  display_name     varchar(120) NOT NULL,           -- 'Seeed Studio XIAO ESP32-C3 + BME280'
  description      text         NULL,
  device_kind      varchar(16)  NOT NULL,           -- 'pi'|'mcu'|'camera'|'gateway' (DEVICE_TYPES)
  hardware_json    jsonb        NOT NULL,           -- { boardModel, connectivity[], powerSource }
  peripherals_json jsonb        NOT NULL,           -- { cameras[], sensors[], actuators[] }
  suggested_roles  text[]       NOT NULL DEFAULT '{}', -- Device.role candidatos
  sensor_blueprint jsonb        NULL,               -- default_sensors[] que se crean al registrar
  is_preset        boolean      NOT NULL DEFAULT false,
  is_active        boolean      NOT NULL DEFAULT true,
  created_at       timestamptz  NOT NULL DEFAULT now(),
  updated_at       timestamptz  NOT NULL DEFAULT now(),
  UNIQUE (vendor, model_code, org_id)
);
```

**`sensor_blueprint`**: un JSON que describe qué sensores lógicos se
crean automáticamente cuando alguien registra un `Device` de esta
plantilla. Ejemplo para el XIAO + BME280 (códigos canónicos alineados
con el frontend — ver §5):

```json
{
  "default_sensors": [
    { "sensor_type": "air_temperature", "unit": "°C",  "name": "BME280 T"  },
    { "sensor_type": "humidity",        "unit": "%RH", "name": "BME280 HR" },
    { "sensor_type": "pressure",        "unit": "hPa", "name": "BME280 P"  }
  ]
}
```

**Beneficio.** Registrar 200 nodos pasa de “escribir 200 + 600 filas
a mano” a “200 POST contra `/v1/devices/register` con el `template_id`
del XIAO” → el backend crea las filas y los 600 sensores derivados.

**Seeds iniciales** (rellenar en migración 0003; ver
[`frontend-alignment.md §7`](./frontend-alignment.md#7-devicetemplate-renombrado-desde-device_models)
para la lista completa de presets):

| vendor | model_code | device_kind | suggested_roles |
|---|---|---|---|
| Seeed | `xiao-esp32c3-bme280` | `mcu` | `{sensors}` |
| Seeed | `xiao-esp32c3-lora-bme280` | `mcu` | `{sensors}` |
| Seeed | `xiao-esp32c3-relay` | `mcu` | `{irrigation, automation}` |
| Raspberry Pi | `pi5-4gb` | `pi` | `{multipurpose, sensors}` |
| Raspberry Pi | `pi5-8gb` | `pi` | `{multipurpose}` |
| Raspberry Pi | `pi5-gateway-lora` | `gateway` | `{backup, multipurpose}` |
| Raspberry Pi | `pi5-ai-camera` | `pi` | `{camera}` |
| Raspberry Pi | `pi-ai-cam-imx500` | `camera` | `{camera}` |

Los IDs (UUIDv7) se fijan una sola vez y nunca cambian; cada XIAO
físico referencia el mismo `template_id` del preset correspondiente.

---

## 5. Catálogo de tipos de sensor (`sensor_types`)

**Tabla nueva.** El campo `sensors.sensor_type VARCHAR(64)` del modelo
actual es texto libre. Eso funciona para 5 sensores pero a 100 000 se
convierte en un pantano de variantes (`temp`, `Temperature`,
`temp_c`...). Lo reemplazamos por un catálogo cerrado y extensible.

```sql
CREATE TABLE sensor_types (
  id              uuid PRIMARY KEY,
  code            varchar(64)  NOT NULL UNIQUE,     -- 'air_temperature', 'humidity', 'pressure', 'soil_moisture', 'vision_event', ...
  display_name    varchar(120) NOT NULL,
  category        varchar(32)  NOT NULL,            -- 'environmental', 'soil', 'vision', 'radio', 'system'
  value_kind      varchar(16)  NOT NULL,            -- 'num' | 'json' | 'enum'
  unit_canonical  varchar(32)  NULL,                -- '°C', '%RH', 'hPa', 'm/s', 'event'. NULL si value_kind != 'num'.
  unit_aliases    text[]       NOT NULL DEFAULT '{}', -- {'C','degC','celsius'} → '°C'
  min_value       double precision NULL,            -- rango plausible para detección de outliers
  max_value       double precision NULL,
  value_schema    jsonb        NULL,                -- JSON Schema (draft 2020-12) para validar value_json
  description     text         NULL,
  is_active       boolean      NOT NULL DEFAULT true,
  created_at      timestamptz  NOT NULL DEFAULT now()
);
```

**Seeds iniciales** — set canónico **alineado con `SensorMetric` del
frontend** (rellenar en la migración 0003). Para una versión más
larga con explicaciones ver
[`frontend-alignment.md §3`](./frontend-alignment.md#3-catálogo-canónico-de-sensor_types):

| `code` | `category` | `value_kind` | `unit_canonical` | `min` | `max` | viene de |
|---|---|---|---|---|---|---|
| `soil_moisture` | soil | num | `%` | 0 | 100 | Sonda de suelo (futuro) |
| `soil_temperature` | soil | num | `°C` | -10 | 60 | Sonda de suelo (futuro) |
| `air_temperature` | environmental | num | `°C` | -40 | 85 | **BME280** |
| `humidity` | environmental | num | `%RH` | 0 | 100 | **BME280** (humedad de aire) |
| `pressure` | environmental | num | `hPa` | 300 | 1100 | **BME280** |
| `ph` | soil | num | `pH` | 0 | 14 | Sonda pH (futuro) |
| `ec` | soil | num | `mS/cm` | 0 | 20 | Sonda EC (futuro) |
| `light_intensity` | environmental | num | `lux` | 0 | 200000 | LDR / BH1750 (futuro) |
| `vpd` | environmental | num | `kPa` | 0 | 10 | **Derivado** (T + HR) |
| `rainfall_24h` | environmental | num | `mm` | 0 | 500 | Pluviómetro (futuro) |
| `wind_speed` | environmental | num | `m/s` | 0 | 80 | Anemómetro (futuro) |
| `gdd_accumulated` | derived | num | `°C·day` | 0 | 10000 | **Derivado** (T media diaria) |
| `vision_event` | vision | json | `event` | — | — | **AI Camera (IMX500)** |
| `lora_link` | radio | json | `link` | — | — | **DX-LR02 / gateway** |
| `cpu_temp` | system | num | `°C` | -20 | 125 | Pi 5 / XIAO |
| `cpu_load` | system | num | `%` | 0 | 100 | Pi 5 |
| `mem_free` | system | num | `MiB` | 0 | 65536 | Pi 5 |
| `disk_free` | system | num | `MiB` | 0 | 16777216 | Pi 5 |
| `battery_v` | system | num | `V` | 0 | 5 | XIAO con LiPo |
| `rssi` | radio | num | `dBm` | -150 | 0 | Cualquier radio recv |

> **Notas importantes**:
> - `humidity` (sin prefijo) = humedad del **aire**. La humedad de
>   suelo es `soil_moisture` (nombre del frontend).
> - `vpd` y `gdd_accumulated` son **métricas derivadas**: las calcula
>   un job del backend a partir de las lecturas reales y se persisten
>   en la misma hypertable.
> - `pressure` no está tipado en el frontend hoy, pero el BME280 lo
>   produce. Cuando el frontend lo añada a `SensorMetric`, debe usar
>   este mismo code.

**Cómo se añade un sensor nuevo en el futuro** (ej: BME680 que mide
calidad de aire):

```sql
INSERT INTO sensor_types (code, display_name, category, value_kind,
                          unit_canonical, min_value, max_value)
VALUES (uuid_v7(), 'aq_iaq', 'BME680 IAQ', 'environmental', 'num',
        'IAQ', 0, 500);
```

…y `sensors.sensor_type_id` ya puede apuntar ahí. Sin tocar Python.

> **Convención.** En la columna `sensors.sensor_type` legacy (string)
> guardamos el `code` del catálogo. La migración 0003 añade
> `sensors.sensor_type_id` como FK opcional y empieza a poblarla; en
> 0005 se hace `NOT NULL` cuando todo está backfilled.

---

## 6. Identidad única por dispositivo

Aquí está el corazón del problema. Cada `Device` necesita responder a
tres preguntas:

1. *¿Qué pieza física eres?* — identificador del hardware (no cambia
   aunque se borre la flash).
2. *¿De quién eres ahora?* — pertenencia a una organización (puede
   cambiar si el dispositivo se revende o se reasigna entre fincas).
3. *¿Cómo te llamo?* — etiqueta humana (puede cambiar).

Tres campos distintos resuelven las tres preguntas:

| Campo | Tipo | Inmutable | Único en | Origen | Ejemplo |
|---|---|---|---|---|---|
| `hardware_uid` | `bytea` (6-32 B) | **Sí** | **Globalmente** | Fabricante | MAC del ESP32-C3, serial del Pi 5 |
| `serial` | `varchar(120)` | Sí (pero el usuario lo asigna) | Por `org_id` | Etiqueta interna AgroFlow | `XIAO-PERU-001` |
| `name` | `varchar(200)` | No | (no requiere unicidad) | Humano | "Sensor invernadero norte" |

### 6.1 `hardware_uid` — el identificador físico

Es el único campo cuya unicidad **global** podemos defender porque
proviene del fabricante. Lo elegimos según el tipo de hardware:

| Hardware | Origen del `hardware_uid` | Tamaño | Cómo obtenerlo |
|---|---|---|---|
| XIAO ESP32-C3 | MAC base programada en eFuse BLK0/BLK3 | 6 B | `esp_efuse_mac_get_default()` en firmware |
| Raspberry Pi 5 | CPU serial (`/proc/cpuinfo` → `Serial`) | 8-16 B | Lectura al boot |
| Raspberry Pi AI Camera | Serial impreso en módulo (no expuesto por software) | hasta 32 B | Captura manual al provisionar |
| DX-LR02 | No tiene UID accesible de fábrica | — | Se usa el UID del MCU que lo aloja |

La columna se almacena como `bytea` (no como string hex) por ahorrar
espacio y permitir un `UNIQUE` natural. La aplicación lo presenta
como hex en upper-case con `:` cada 2 bytes
(`A4:CF:12:3B:8E:F0` para una MAC).

**Por qué no `varchar`:** los XIAO repiten formato (MAC EUI-48), las
Pi otro (serial 16 hex), y mezclar normalizaciones (mayúsculas /
guiones / dos puntos) ha causado bugs reales en sistemas industriales.
Como `bytea`, el invariante es “es el mismo si es el mismo”.

### 6.2 `serial` — etiqueta interna por organización

Es lo que se imprime en la pegatina física y lo que el operario lee
en campo. Tiene que ser legible y único **dentro de la organización**
para que el operario no se confunda. Convención sugerida (no impuesta
por el backend, sólo recomendada):

```
<MODEL_CODE>-<COUNTRY>-<NNNN>
xiao-esp32c3-PE-0001
pi5-CO-0014
```

El backend deja al cliente elegir el formato. La única validación es
`UNIQUE (org_id, serial)`.

### 6.3 `name` — etiqueta humana

Lo más volátil. No requiere unicidad. Se puede cambiar desde la app
móvil sin migraciones.

### 6.4 Identidades derivadas (MQTT)

El backend deriva automáticamente:

- `mqtt_username`: `dev_<device_id_short>` (12 primeros chars del
  UUIDv7 del device). Único global.
- `mqtt_password`: aleatorio 32 chars base64, se entrega **una sola
  vez** al cliente al registrar el dispositivo. Hashed en
  `infra/mosquitto/passwords`.
- ACLs: derivadas del `org_id` y los `sensor_id` / `actuator_id` que
  cuelgan del device. Se regeneran al alta/baja.

### 6.5 Caso patológico: dos chips con la misma MAC

Pasa más a menudo de lo que parece (errores de fábrica, clones).
Política:

- El primer `Device` que llega con esa MAC se acepta.
- El segundo registro con la misma `hardware_uid` **rechaza** la
  petición con `409 Conflict` y devuelve el `org_id` del registro
  existente para que soporte humano decida.
- No se permite crear un `Device` sin `hardware_uid` salvo en modo
  *legacy* (campo nullable hasta que la migración 0004 backfilee).

---

## 7. Qué datos publica exactamente cada hardware

Esta sección define **el JSON exacto** que llega al broker y al
backend desde cada pieza. Es la fuente de verdad para los validadores
Pydantic de §8.

Todas las cadenas en UTF-8. Todos los `ts` en epoch seconds UTC, `int`.
Todos los tópicos siguen la jerarquía del blueprint:

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading      QoS 0
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/state      QoS 1, retain
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/command    QoS 1
agroflow/<orgId>/<deviceId>/heartbeat                       QoS 0
agroflow/<orgId>/<deviceId>/log                             QoS 0
agroflow/<orgId>/<fieldId>/<zoneId>/alert                   QoS 1
```

UUIDs se serializan **sin guiones** (32 chars hex) para mantener los
tópicos compactos.

### 7.1 XIAO ESP32-C3 + BME280 (nodo sensor)

Cada nodo XIAO emite hasta **5 series** distintas (códigos canónicos
de §5):

| `sensor_type` | unidad | de dónde sale |
|---|---|---|
| `air_temperature` | `°C` | BME280 |
| `humidity` | `%RH` | BME280 (humedad del aire) |
| `pressure` | `hPa` | BME280 |
| `battery_v` | `V` | ADC interno del XIAO leyendo divisor |
| `cpu_temp` | `°C` | Sensor de temperatura interno del ESP32-C3 |

**Payload de una lectura (un mensaje por sensor):**

```json
{
  "ts": 1747680000,
  "v": 23.4,
  "u": "°C",
  "q": 0
}
```

Significado de cada campo:

| Campo | Tipo | Obligatorio | Notas |
|---|---|---|---|
| `ts` | int (epoch UTC) | sí | Si el reloj del MCU no está sincronizado, el firmware envía `ts: 0` y el subscriber del backend rellena `ts = received_at`, marcando `q=2`. |
| `v` | number | sí (si `value_kind=num`) | Float. Resolución sugerida: 2 decimales para T/HR/V, 0 para P. |
| `u` | string | sí | Debe coincidir con `sensor_types.unit_canonical` o con un alias. El backend normaliza. |
| `q` | int (0..255) | no | Calidad. 0 = ok. Ver tabla §7.6. |

**Mapeo a `telemetry_readings`:**

```text
ts          ← payload.ts (o received_at si payload.ts==0)
sensor_id   ← tópico
zone_id     ← sensor.zone_id (denormalizado al INSERT)
value_num   ← payload.v
value_json  ← NULL
quality_flag ← payload.q
received_at ← now()
```

**Cadencia.** 5 minutos en producción. Bursting permitido (varias
lecturas en una ráfaga MQTT al despertar de deep-sleep): el backend
no impone rate-limit por sensor pero sí marca `q=4` si recibe más de
60 lecturas/minuto en un sensor (probable bug de firmware).

**Casos especiales del BME280 que el backend debe tolerar:**

- *Sensor caliente al despertar.* Las primeras 1–2 lecturas tras el
  boot suben 1–2 °C por auto-calentamiento. El firmware **debe**
  descartar la primera muestra y mandar `q=2` en la segunda. Es
  responsabilidad del firmware; el backend solo etiqueta y archiva.
- *Humedad fuera de rango.* Si HR > 100 % o < 0 %, el backend
  **mantiene** el valor (no clamp) pero sube `q=8` (fuera de rango)
  y dispara un `Alert` si pasa N veces seguidas en una ventana.
- *Presión 0.* Lectura inválida (I²C falló). Firmware no debe enviarlo.
  Si llega, el backend lo descarta y emite log al tópico
  `agroflow/<org>/<dev>/log`.

### 7.2 Raspberry Pi 5 (gateway o edge)

La Pi 5 publica **telemetría de sistema** (no de cultivo): se trata
exactamente como sensores, sólo que el `sensor_type` es de la
categoría `system`. Lista mínima:

| `sensor_type` | unidad | fuente Linux |
|---|---|---|
| `cpu_load` | `%` | `/proc/loadavg` o `psutil.cpu_percent()` |
| `cpu_temp` | `°C` | `/sys/class/thermal/thermal_zone0/temp` |
| `mem_free` | `MiB` | `/proc/meminfo` |
| `disk_free` | `MiB` | `df` del rootfs |
| `uptime_s` | `s` | `/proc/uptime` |
| `net_rx_kbps` | `kbps` | `/proc/net/dev` |
| `net_tx_kbps` | `kbps` | `/proc/net/dev` |

Mismo payload que §7.1.

Además, una Pi en rol `gateway` publica métricas radio del DX-LR02
(ver §7.4).

### 7.3 Raspberry Pi AI Camera (IMX500)

La cámara cuelga del `Device` Pi, pero produce un `Sensor` lógico
independiente con `sensor_type='vision_event'`. Como es `value_kind=json`,
el campo principal es `vj`.

**Payload de un evento de inferencia:**

```json
{
  "ts": 1747680000,
  "vj": {
    "model": "mobilenet-ssd-v2",
    "model_rev": "imx500-2024.10",
    "duration_ms": 33,
    "detections": [
      {
        "class": "person",
        "score": 0.92,
        "bbox": [120, 200, 180, 340],
        "track_id": "t_4f3a"
      },
      {
        "class": "vehicle",
        "score": 0.78,
        "bbox": [600, 220, 760, 380]
      }
    ],
    "frame_id": 18234,
    "img_ref": "media/2026/05/20/cam01-0001.jpg"
  },
  "q": 0
}
```

JSON Schema asociado (resumido):

```jsonc
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": ["model", "detections"],
  "properties": {
    "model":        { "type": "string", "maxLength": 64 },
    "model_rev":    { "type": "string", "maxLength": 32 },
    "duration_ms":  { "type": "integer", "minimum": 0, "maximum": 60000 },
    "frame_id":     { "type": "integer", "minimum": 0 },
    "img_ref":      { "type": "string", "maxLength": 512 },
    "detections": {
      "type": "array",
      "maxItems": 32,
      "items": {
        "type": "object",
        "required": ["class", "score"],
        "properties": {
          "class":    { "type": "string", "maxLength": 64 },
          "score":    { "type": "number", "minimum": 0, "maximum": 1 },
          "bbox":     { "type": "array", "items": { "type":"integer" },
                        "minItems": 4, "maxItems": 4 },
          "track_id": { "type": "string", "maxLength": 16 }
        }
      }
    }
  }
}
```

Este `value_schema` se guarda en `sensor_types.value_schema` y el
subscriber lo aplica al INSERT con `jsonschema.validate(...)`.
Mensajes que fallen validación se persisten igual con `q=16` (schema
violation) y se loguean — preferimos archivar datos sospechosos a
perderlos.

**Lo que NO debe venir aquí:**

- Frames crudos o JPEGs base64. Si hay imagen, va por HTTP a
  `POST /v1/media/assets` y aquí solo viaja la referencia `img_ref`.
- Tensores brutos del IMX500.
- Más de 32 detecciones por evento. Si hay más, el agente edge **debe**
  agrupar / muestrear / truncar.

### 7.4 DX-LR02 (LoRa ASR6601) — telemetría de radio

El DX-LR02 no es un `Device` propio: vive dentro de un nodo XIAO o de
una Pi gateway. Pero emite **telemetría operacional valiosa** que se
modela como sensores `system`:

| `sensor_type` | unidad | descripción |
|---|---|---|
| `rssi` | `dBm` | RSSI del último paquete recibido |
| `snr` | `dB` | SNR del último paquete |
| `lora_link` | `link` (json) | Métricas agregadas: frames enviados, recibidos, perdidos, retransmisiones |
| `lora_duty_cycle` | `%` | Uso del duty-cycle en la última hora (clave en EU868) |

Payload de `lora_link` (json):

```json
{
  "ts": 1747680000,
  "vj": {
    "freq_mhz": 915.0,
    "sf": 9,
    "bw_khz": 125,
    "cr": "4/5",
    "tx_power_dbm": 22,
    "frames_tx": 144,
    "frames_rx": 142,
    "frames_dropped": 2,
    "duty_cycle_pct": 0.42
  },
  "q": 0
}
```

Cadencia: una vez por hora desde el gateway, o cada vez que cambian
los parámetros radio.

### 7.5 Heartbeats y telemetría de salud (todos)

Todos los `Device` publican un heartbeat con la misma estructura, sin
importar el tipo. Cumple el contrato del blueprint:

```json
{
  "ts": 1747680000,
  "uptime_s": 12345,
  "fw": "agroflow-xiao-lora/1.2.3",
  "ip": "192.168.1.42",
  "rssi": -67,
  "free_heap_b": 184320,
  "reset_reason": "power_on"
}
```

Tópico: `agroflow/<orgId>/<deviceId>/heartbeat`. QoS 0. No retain.

**Cadencia:**

| Tipo de device | Heartbeat cada |
|---|---|
| MCU a batería (XIAO) | 1 hora |
| MCU a red eléctrica | 5 min |
| Pi (cualquier rol) | 1 min |
| Camera (siempre vía Pi) | hereda de la Pi |
| Gateway LoRa | 1 min |

**El backend actualiza `Device.last_seen_at` al recibir** y dispara
una transición `online` ↔ `offline` cuando se cumple el patrón.

### 7.6 Tabla de `quality_flag` (canónica)

| Valor | Significado | Acción del backend |
|---|---|---|
| 0 | OK | Persistir, sin alerta. |
| 1 | Cerca de límite operativo | Persistir. |
| 2 | Reloj no sincronizado, `ts` puesto por backend | Persistir, mostrar warning en UI. |
| 4 | Sospecha de spam (>60 muestras/min) | Persistir, alerta de operación. |
| 8 | Valor fuera de rango plausible (`min..max`) | Persistir, `Alert` si N veces consecutivas. |
| 16 | Falla de validación de schema (vision_event etc.) | Persistir, log. |
| 32 | Lectura sintética (relleno/imputación) | Persistir, NO usar en reglas. |
| 64..255 | Reservados | — |

Es bitmask: un mismo valor puede ser `8 | 2 = 10` (fuera de rango y
sin sync). En queries comunes filtramos con `quality_flag & 32 = 0`
para excluir sintéticos.

---

## 8. Validaciones Pydantic — contrato del backend

Esquemas que vivirán en `src/agroflow/modules/telemetry/schemas.py`
(a crearse en la siguiente entrega del backend).

```python
# src/agroflow/modules/telemetry/schemas.py
from __future__ import annotations
from datetime import datetime, timezone
from typing import Annotated, Any
from pydantic import BaseModel, Field, model_validator


# -------- Payload genérico de reading -----------------------------------------
class ReadingIn(BaseModel):
    """Lo que envía el dispositivo a `.../sensor/reading`."""
    ts: Annotated[int, Field(ge=0, le=4_102_444_800)]  # 0..año 2100
    v:  float | None = None      # value_num
    vj: dict[str, Any] | None = None  # value_json (cámara, lora_link, etc.)
    u:  str | None = None        # unidad declarada; el backend la normaliza
    q:  Annotated[int, Field(ge=0, le=255)] = 0

    @model_validator(mode="after")
    def _at_least_one_value(self) -> "ReadingIn":
        if self.v is None and self.vj is None:
            raise ValueError("reading must have 'v' or 'vj'")
        return self


# -------- Heartbeat ------------------------------------------------------------
class HeartbeatIn(BaseModel):
    ts: int = Field(ge=0)
    uptime_s: int = Field(ge=0)
    fw: str = Field(max_length=64)
    ip: str | None = Field(default=None, max_length=45)  # IPv6 max len
    rssi: int | None = Field(default=None, ge=-150, le=0)
    free_heap_b: int | None = Field(default=None, ge=0)
    reset_reason: str | None = Field(default=None, max_length=32)


# -------- Registro de dispositivo (POST /v1/devices/register) ------------------
class SensorBlueprintIn(BaseModel):
    sensor_type: str       # code del catálogo sensor_types
    unit: str
    name: str | None = None


class DeviceRegisterIn(BaseModel):
    serial: str = Field(min_length=3, max_length=120)
    hardware_uid_hex: Annotated[str, Field(pattern=r"^[0-9A-F:]{11,95}$")]  # 6-32 B hex
    template_code: str     # FK por código a device_templates (vendor/model_code)
    farm_id: str | None = None
    zone_id: str | None = None
    transport: str = Field(pattern=r"^(wifi|ble|lora|ethernet)$")
    firmware: str | None = Field(default=None, max_length=64)
    meta: dict[str, Any] = Field(default_factory=dict)
    sensors: list[SensorBlueprintIn] = Field(default_factory=list)
    # Si está vacío, el backend usa device_templates.sensor_blueprint.default_sensors


class DeviceRegisterOut(BaseModel):
    device_id: str
    mqtt_username: str
    mqtt_password: str  # única vez en claro
    sensor_ids: list[str]
    org_id: str
```

**Reglas que aplica el subscriber al recibir un mensaje:**

1. Parsear topic → `(org_id, farm_id, zone_id, sensor_id)`.
2. Cargar `sensor` desde caché (TTL 60 s). Si no existe →
   descartar + log `unknown_sensor`.
3. Validar payload con `ReadingIn`.
4. Si `sensor_types.value_kind = 'num'`: requerir `v` y normalizar
   `u` contra `unit_canonical`/`unit_aliases`. Si discrepa → `q |= 8`.
5. Si `sensor_types.value_kind = 'json'`: requerir `vj`. Validar
   contra `sensor_types.value_schema` con `jsonschema`. Falla →
   `q |= 16` pero persistir.
6. Aplicar `min_value` / `max_value` para outliers (`q |= 8` si fuera).
7. INSERT en `telemetry_readings`.

---

## 9. Provisioning a escala

El cuello de botella operacional cuando hay 200 nodos en una caja: hay
que hacer que cada uno aparezca solo en el backend, en la org
correcta, sin que un humano teclee 200 veces.

Tres modos soportados.

### 9.1 Modo manual (1 dispositivo / sesión)

Para soporte, ferias, demos:

1. Operario en la app: *Añadir dispositivo* → escanea QR / introduce
   `hardware_uid` en hex y `model_code`.
2. App llama `POST /v1/devices/register` con los campos de §8.
3. Backend responde con `mqtt_password` (única vez en claro).
4. App muestra QR con `{ssid, mqtt_user, mqtt_pass, broker_host}` que
   el firmware del XIAO lee con la cámara o por BLE en su primer
   arranque.

### 9.2 Modo bulk (CSV import)

Para clientes que reciben un lote de 200 nodos pre-flasheados:

```
POST /v1/devices/bulk-import
Content-Type: text/csv

serial,hardware_uid_hex,template_code,farm_id,zone_id
xiao-PE-0001,A4:CF:12:3B:8E:F0,xiao-esp32c3-lora,fld-001,zone-A
xiao-PE-0002,A4:CF:12:3B:8E:F1,xiao-esp32c3-lora,fld-001,zone-A
...
```

Respuesta: stream NDJSON con un objeto por línea
(`{serial, device_id, mqtt_username, mqtt_password}` o error).
Idempotente sobre `hardware_uid_hex`: reintentar la misma línea no
duplica.

Pre-condiciones:

- Todos los `template_code` ya existen en `device_templates`.
- El cliente que llama tiene rol `admin` en la org destino.
- Los `farm_id`/`zone_id` pertenecen a la misma org.

### 9.3 Modo zero-touch (claim por token, recomendado en producción)

Inspirado en el patrón JITP/Fleet Provisioning de AWS / Azure pero sin
sus dependencias. El fabricante (o el equipo AgroFlow) graba en el
firmware del XIAO un **claim token** compartido por lote
(no por unidad). El dispositivo:

1. Al primer boot, conecta a un AP de configuración (o usa Wi-Fi
   provisto por instalador) y llama:
   `POST /v1/devices/claim` con `{hardware_uid_hex, model_code,
   claim_token, lot_id}`.
2. El backend valida `claim_token` contra `provisioning_lots`
   (tabla nueva). Si ok:
   - Crea `Device` en estado `provisioned` **sin org_id asignada
     todavía** (queda en una org `__limbo` por lote).
   - Genera `mqtt_user`/`mqtt_pass` y los devuelve.
3. Un admin de la org final entra a la app, escanea el QR del
   dispositivo y llama `POST /v1/devices/{id}/adopt` →
   el Device pasa de `__limbo` a la org real.
4. El backend rota la pass MQTT y la ACL al adoptar.

Ventaja: el operario que monta el sensor en campo no necesita
credenciales de la org final; basta con el token de lote.

**Modelo nuevo** para soportar esto:

```sql
CREATE TABLE provisioning_lots (
  id              uuid PRIMARY KEY,        -- UUIDv7
  lot_code        varchar(64) NOT NULL UNIQUE,
  template_id     uuid NOT NULL REFERENCES device_templates(id),
  claim_token_hash bytea NOT NULL,         -- bcrypt(token)
  max_devices     int NOT NULL,            -- p.ej. 200
  claimed_count   int NOT NULL DEFAULT 0,
  expires_at      timestamptz NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now()
);
```

El token vive en flash de cada nodo del lote. Si se compromete,
el lote se revoca completo y se vuelve a flashear.

---

## 10. Escalabilidad multi-región

Objetivo: poder pasar de 5 fincas / 5 k sensores a cientos de fincas
y ~100 k sensores sin reescribir el modelo de datos. Y prepararse
para más allá.

### 10.1 Particionado de la hypertable de telemetría

Hoy `telemetry_readings` se particiona sólo por tiempo
(`chunk_interval='1 day'`). Para multi-región añadimos **space
partitioning** por `org_id`:

```sql
SELECT create_hypertable(
  'telemetry_readings', 'ts',
  partitioning_column => 'org_id',
  number_partitions   => 16,        -- ajustar a número de cores (2x cores)
  chunk_time_interval => INTERVAL '1 day'
);
```

> ⚠️ Esto **requiere añadir `org_id` a `telemetry_readings`** (hoy se
> alcanza por join con `sensor → device → org`). Lo desnormalizamos
> al INSERT desde el subscriber. Coste: 16 bytes por fila; beneficio:
> queries por org se escanean solo en sus chunks, y se puede mover el
> almacenamiento por org a tablespaces / nodos distintos.

**Continuous aggregates por hora y por día**, ya bucketizados por
zona, para que la UI no escanee la cruda:

```sql
CREATE MATERIALIZED VIEW telemetry_readings_1h
WITH (timescaledb.continuous) AS
SELECT time_bucket('1 hour', ts) AS ts_bucket,
       org_id, zone_id, sensor_id,
       avg(value_num)  AS avg_v,
       min(value_num)  AS min_v,
       max(value_num)  AS max_v,
       count(*)        AS n
FROM telemetry_readings
WHERE value_num IS NOT NULL
GROUP BY 1, 2, 3, 4;
```

Una segunda vista a `1 day` para gráficas mensuales.

### 10.2 Compresión y retención por organización

La compresión TimescaleDB hace queries 4–10× más rápidas y reduce
~10× el espacio en disco para datos antiguos. Configuración:

- Compresión automática tras 7 días (env `TSDB_COMPRESSION_AFTER_DAYS`,
  ya existente).
- Retención cruda: 90 días por defecto, pero **por org** pueden
  pagarse extensiones (configurable en `organizations.retention_days`).
- Datos comprimidos: indefinidos, accesibles vía continuous aggregates.

### 10.3 Sharding de la base de datos

A escala de 100 k sensores el problema no es Timescale (aguanta) sino
ruido entre tenants. Tres escalones según crecimiento:

| Escalón | Estrategia | Cuándo |
|---|---|---|
| **A. Single DB** | Una sola Postgres+Timescale, space partitioning por `org_id`. | < 50 fincas. **Es lo que arrancamos.** |
| **B. Read replicas** | Master para escritura del subscriber + 1-2 réplicas para queries de la app. | > 50 fincas o > 5 req/s. |
| **C. Citus / per-tenant DB** | Citus extension distribuye chunks por `org_id` entre N nodos. Alternativa: una DB por org grande. | > 500 fincas o > 50 k sensores. |

El esquema **ya soporta el escalón C sin cambios** porque `org_id`
está en cada tabla. La migración a Citus consiste en activar la
extensión y declarar la `distribution column = org_id`.

### 10.4 Federación de brokers MQTT (multi-región)

Mosquitto **no clusteriza**. Para multi-región hay dos rutas:

- **Ruta A (más simple): Mosquitto bridge.** Cada finca con
  conectividad inestable corre un Mosquitto local en la Pi y bridgea
  selectivamente a un broker central. Útil para campos rurales.
- **Ruta B (cuando crezca): EMQX cluster en cloud.** El subscriber del
  backend habla con el cluster en vez de con un Mosquitto único.
  EMQX soporta 100 M conexiones en cluster y se federa entre
  regiones. Sustituimos Mosquitto sin tocar el modelo de datos.

Documentamos los dos caminos. El despliegue actual sigue siendo
Mosquitto único (alineado con `docker-compose.yml`).

### 10.5 Data residency y compliance

La unicidad por org permite mover físicamente los datos de una
organización a una región (GDPR, ley datos en Costa Rica, etc.) sin
afectar al resto:

- Asignar a `organizations` una columna `data_region` (`eu-west`,
  `us-east`, `latam-south`).
- En despliegue multi-región, el `subscriber` enruta INSERTs a la DB
  de la región correspondiente. El espejo es la federación de
  brokers.

Esto es **diseño**, no roadmap inmediato. Lo importante: las llaves no
nos van a impedir hacerlo.

---

## 11. Cambios al esquema de base de datos

Resumen consolidado de TODO lo que cambia respecto al
`0001_initial_schema` actual:

### 11.1 Tablas nuevas

| Tabla | Propósito | Migración |
|---|---|---|
| `device_templates` | Catálogo de hardware soportado (antes `device_models`). | 0003 |
| `sensor_types` | Catálogo de tipos de sensor. | 0003 |
| `provisioning_lots` | Lotes con claim_token para zero-touch. | 0004 |
| `harvest_cycles` | Ciclo productivo por zona (deuda del frontend). | 0008 |
| `harvests` | Cosecha registrada (deuda del frontend). | 0008 |
| `camera_streams` | Catálogo de streams por zona. | 0009 |
| `user_preferences` | Sync de preferencias multi-dispositivo. | 0010 |

### 11.2 Columnas añadidas

| Tabla | Columna | Tipo | Default | Migración |
|---|---|---|---|---|
| `devices` | `transport` | `varchar(16) NOT NULL` | `'wifi'` | 0002 |
| `devices` | `meta_json` | `jsonb NULL` | — | 0002 |
| `devices` | `hardware_uid` | `bytea NULL` (luego NOT NULL) | — | 0004 |
| `devices` | `template_id` | `uuid REFERENCES device_templates(id) NULL` | — | 0004 |
| `devices` | `role` | `varchar(20) NOT NULL` | `'sensors'` | 0002 |
| `sensors` | `sensor_type_id` | `uuid REFERENCES sensor_types(id) NULL` | — | 0003 |
| `telemetry_readings` | `org_id` | `uuid NOT NULL` | (backfill) | 0005 |
| `organizations` | `data_region` | `varchar(32) NULL` | — | 0006 (futuro) |
| `organizations` | `retention_days` | `int NOT NULL` | `90` | 0006 (futuro) |

### 11.3 Constraints nuevos

```sql
-- 0002
ALTER TABLE devices
  ADD CONSTRAINT transport_valid
  CHECK (transport IN ('wifi','lora','ethernet','ble'));

-- 0004
ALTER TABLE devices
  ADD CONSTRAINT uq_devices_hardware_uid UNIQUE (hardware_uid);

ALTER TABLE devices
  ADD CONSTRAINT uq_devices_org_serial UNIQUE (org_id, serial);
-- Reemplaza el UNIQUE global de serial actual (que es demasiado estricto).
```

### 11.4 Índices nuevos

```sql
CREATE INDEX ix_devices_template ON devices(template_id);
CREATE INDEX ix_devices_hardware_uid ON devices(hardware_uid);
CREATE INDEX ix_sensors_type ON sensors(sensor_type_id);

-- Sobre la hypertable (después del space partitioning):
CREATE INDEX ix_telemetry_org_zone_ts
  ON telemetry_readings(org_id, zone_id, ts DESC);
```

### 11.5 Lo que NO cambia

- Las PKs UUIDv7 actuales.
- El modelo `Command` (estados `queued → ack | failed | expired`):
  ya soporta latencias largas de LoRa.
- Los tópicos MQTT.
- El esquema de `alerts`, `rules`, `rule_executions`, `audit_log`.

---

## 12. Plan de migraciones

Aditivas, idempotentes, una por hito. Cada una se aplica con
`alembic upgrade head` y reversible con `downgrade -1`.

| Migración | Contenido | Riesgo | Downtime |
|---|---|---|---|
| `0002_devices_transport_meta` | Añade `transport` y `meta_json`. Defaults seguros. | Bajo. | Ninguno. |
| `0003_catalogs` | Crea `device_templates` y `sensor_types`. Seeds. Añade `sensors.sensor_type_id` nullable + FK. | Medio (seeds importantes). | Ninguno. |
| `0004_hardware_uid_and_template` | Añade `devices.hardware_uid`, `devices.template_id`. UNIQUE por `(org_id, serial)`. Constraint legacy de `serial` global → drop. | Medio (drop de constraint). | Recomendado fuera de horario. |
| `0005_telemetry_org_id_and_space_partition` | Añade `telemetry_readings.org_id`, backfill desde `sensors`, recrea hypertable con space partitioning. | **Alto** (recrea hypertable). | Sí, ventana corta. Probar en staging. |
| `0006_org_data_region_retention` | Multi-región: columnas en `organizations`. | Bajo. | Ninguno. |

**Plan de backfill (0005):** se hace en una sola transacción a nivel
de chunk si el volumen lo permite, o en lotes con `pg_dump`/replay
si no. El subscriber se detiene 60-180 s; los publishers MQTT
acumulan en el broker (QoS 0 = pérdidas aceptables; QoS 1 = retain).

---

## 13. Invariantes verificables (checklist)

Cosas que un test (o una query manual) debe poder demostrar siempre.

```sql
-- I1. Ningún hardware_uid duplicado.
SELECT hardware_uid, count(*)
FROM devices
WHERE hardware_uid IS NOT NULL
GROUP BY 1 HAVING count(*) > 1;
-- Expected: 0 rows.

-- I2. Cada Device tiene una plantilla válida (plantilla puede ser preset global o de su org).
SELECT d.id FROM devices d
LEFT JOIN device_templates t ON t.id = d.template_id
WHERE d.template_id IS NOT NULL AND t.id IS NULL;
-- Expected: 0 rows.

-- I3. Cada Sensor referencia un sensor_type del catálogo (post 0003).
SELECT s.id FROM sensors s
LEFT JOIN sensor_types t ON t.id = s.sensor_type_id
WHERE s.sensor_type_id IS NULL OR t.id IS NULL;
-- Expected: 0 después de la migración de backfill.

-- I4. telemetry_readings.org_id coincide con sensors.device.org_id.
SELECT tr.sensor_id
FROM telemetry_readings tr
JOIN sensors s ON s.id = tr.sensor_id
JOIN devices d ON d.id = s.device_id
WHERE tr.org_id <> d.org_id
LIMIT 5;
-- Expected: 0 rows.

-- I5. (Por org) los serial son únicos.
SELECT org_id, serial, count(*)
FROM devices
GROUP BY 1, 2 HAVING count(*) > 1;
-- Expected: 0 rows.

-- I6. mqtt_username único global.
SELECT mqtt_username, count(*)
FROM devices GROUP BY 1 HAVING count(*) > 1;
-- Expected: 0 rows.

-- I7. Heartbeats actualizan last_seen_at (smoke).
SELECT d.id, d.last_seen_at, NOW() - d.last_seen_at AS lag
FROM devices d
WHERE d.status = 'online'
  AND d.last_seen_at < NOW() - INTERVAL '30 minutes';
-- Expected: 0 rows en condiciones normales.
```

Estas siete queries deberían correr como parte de un *health check*
periódico (cron interno o job APScheduler) y emitir alertas si
alguna devuelve filas.

---

## 14. Anexos

### Anexo A — Cómo se ve un nodo XIAO en la DB después de registrarse

```text
organizations
  ──────────────────────────────────────────────
  id=01H...               name='Cooperativa Norte'

device_templates
  ──────────────────────────────────────────────
  id=01H...A              vendor='Seeed'  model_code='xiao-esp32c3-lora-bme280'
  is_preset=true          suggested_roles={sensors}

devices
  ──────────────────────────────────────────────
  id=01H...B              org_id=01H...
  serial='xiao-PE-0001'   hardware_uid=A4:CF:12:3B:8E:F0
  template_id=01H...A     type='mcu'        role='sensors'
  transport='lora'        mqtt_username='dev_01h_b'
  status='online'         firmware='agroflow-xiao-lora/1.2.3'

sensors
  ──────────────────────────────────────────────
  id=01H...C  device_id=01H...B  sensor_type_id=(air_temperature) unit='°C'   name='BME280 T'
  id=01H...D  device_id=01H...B  sensor_type_id=(humidity)        unit='%RH'  name='BME280 HR'
  id=01H...E  device_id=01H...B  sensor_type_id=(pressure)        unit='hPa'  name='BME280 P'
  id=01H...F  device_id=01H...B  sensor_type_id=(battery_v)       unit='V'    name='LiPo'
```

Cuando llega una lectura por MQTT al tópico
`agroflow/<org>/<field>/<zone>/01H...C/reading`, el subscriber:

1. Resuelve `sensor_id=01H...C` → carga `sensor` + `sensor_type`.
2. Valida payload con `ReadingIn` (§8).
3. INSERT en `telemetry_readings` con
   `org_id=01H..., zone_id=..., sensor_id=01H...C, value_num=23.4, ts=...`.

### Anexo B — Cardinalidad esperada y dimensionado

Asumiendo: 5 sensores ambientales por nodo XIAO + 7 system por Pi,
muestreo cada 5 min, 1 año:

| Escenario | Nodos | Sensores | Filas/año |
|---|---|---|---|
| MVP modesto | 50 fincas × 20 nodos | ~10 000 | ~1 050 M (~1 B) |
| Producto | 500 fincas × 50 nodos | ~250 000 | ~26 B |
| Multi-región | 5 000 fincas × 50 nodos | 1 250 000 | ~131 B |

Para 26 B filas/año con compresión × 8 y space partitioning,
Timescale en una sola Postgres bien dimensionada (32 vCPU, 128 GB
RAM, NVMe) sigue siendo viable. Por encima de eso: Citus o per-tenant
DB.

### Anexo C — Tabla de referencia rápida: campo del payload ↔ columna DB

| Payload | Columna |
|---|---|
| `ts` | `telemetry_readings.ts` (epoch → `timestamptz`) |
| `v` | `telemetry_readings.value_num` |
| `vj` | `telemetry_readings.value_json` |
| `u` | (se valida contra `sensor_types.unit_canonical`, no se persiste) |
| `q` | `telemetry_readings.quality_flag` |
| `topic.org_id` | `telemetry_readings.org_id` |
| `topic.zone_id` | `telemetry_readings.zone_id` |
| `topic.sensor_id` | `telemetry_readings.sensor_id` |
| (server-side) | `telemetry_readings.received_at` |

### Anexo D — Referencias externas

- Espressif. *ESP-IDF — Miscellaneous System APIs.* https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/system/misc_system_api.html
- ESP32 Forum. *MAC address — is it unique?* https://esp32.com/viewtopic.php?t=2914
- AWS. *How to automate onboarding of IoT devices to AWS IoT Core at scale with Fleet Provisioning.* https://aws.amazon.com/blogs/iot/how-to-automate-onboarding-of-iot-devices-to-aws-iot-core-at-scale-with-fleet-provisioning/
- Microsoft Azure. *Blueprint for zero-touch provisioning of IoT devices at scale.* https://azure.microsoft.com/en-us/blog/the-blueprint-to-securely-solve-the-elusive-zerotouch-provisioning-of-iot-devices-at-scale/
- TimescaleDB. *Hypertables and partitioning.* https://docs.tigerdata.com/use-timescale/latest/hypertables/
- EMQ. *Comparison of Open Source MQTT Brokers.* https://www.emqx.com/en/blog/a-comprehensive-comparison-of-open-source-mqtt-brokers-in-2023
- Bosch Sensortec. *BME280 Datasheet.* https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf
- AgroFlow. [`hardware-spec.md`](./hardware-spec.md) — qué es cada pieza.
- AgroFlow. [`backend-blueprint.md`](./backend-blueprint.md) — especificación canónica del backend.
