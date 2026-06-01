# AgroFlow AI — Diseño del bridge LoRa↔MQTT (`lora_bridge`)

> **Estado:** diseño cerrado, sin implementación. Stub vivo en
> [`firmware-pi5-design.md §11.2`](./firmware-pi5-design.md#112-lora_bridgepy-stub-v1).
> Este documento es la traducción canónica que el implementador de V2
> debe seguir cuando llegue el hardware. No hay decisiones abiertas.
> Cada bloque de pseudocódigo es estructural: nombres de funciones,
> parámetros y orden, no Python ejecutable.
>
> **Fuentes canónicas que este documento referencia y respeta sin
> reinterpretar** (todo cambio sustantivo se eleva como TODO, no se
> resuelve aquí):
>
> - [`hardware-spec.md`](./hardware-spec.md) §3.5, §6.3, §6.4, §7.5, Anexo A
> - [`data-model-spec.md`](./data-model-spec.md) §7.4, §7.5
> - [`backend-blueprint.md`](./backend-blueprint.md) §9.1, §9.2, §16.2
> - [`firmware-pi5-design.md`](./firmware-pi5-design.md) §4.3, §4.4, §11.2

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Rol en la arquitectura](#2-rol-en-la-arquitectura)
3. [Hardware setup — DX-LR02 conectado a la Pi 5](#3-hardware-setup--dx-lr02-conectado-a-la-pi-5)
4. [La trama LoRa propietaria — especificación canónica](#4-la-trama-lora-propietaria--especificación-canónica)
5. [Cache local de mapeo (SQLite)](#5-cache-local-de-mapeo-sqlite)
6. [Store-and-forward para resiliencia](#6-store-and-forward-para-resiliencia)
7. [Arquitectura interna del bridge](#7-arquitectura-interna-del-bridge)
8. [ACLs especiales del gateway en Mosquitto](#8-acls-especiales-del-gateway-en-mosquitto)
9. [Manejo de errores y resiliencia](#9-manejo-de-errores-y-resiliencia)
10. [Métricas Prometheus a exponer](#10-métricas-prometheus-a-exponer)
11. [Endpoints del backend que necesita el bridge](#11-endpoints-del-backend-que-necesita-el-bridge)
12. [Decisiones a validar con hardware real](#12-decisiones-a-validar-con-hardware-real)
13. [Riesgos y trabajo futuro](#13-riesgos-y-trabajo-futuro)

---

## 1. Resumen ejecutivo

El `lora_bridge` es el subsistema del firmware Pi 5 (descrito en
[`firmware-pi5-design.md`](./firmware-pi5-design.md)) que **traduce
tráfico LoRa propietario en mensajes MQTT** del contrato canónico del
backend ([`backend-blueprint.md §9.1`](./backend-blueprint.md#91-jerarquía-de-topics)).
Corre en una Pi 5 cuyo `Device.role` es `backup` o `multipurpose` (los
dos roles del enum `DEVICE_ROLES` del backend en los que tiene sentido
operar como gateway LoRa; el término informal "gateway" usado en
[`hardware-spec.md §6.3`](./hardware-spec.md#63-dx-lr02--trama-lora-entre-nodo-y-gateway)
se mapea a estos roles — ver nota en
[`firmware-pi5-design.md §4.4`](./firmware-pi5-design.md#44-modo-selector)).
Se activa cuando `AGROFLOW_LORA_BRIDGE_ENABLED=true` y un DX-LR02 está
conectado por UART (Anexo A de `hardware-spec.md`). Su responsabilidad
única es **escuchar la radio, decodificar, resolver identidades y
republicar al broker central** en nombre de los nodos LoRa remotos
(típicamente XIAO ESP32-C3 a batería).

Lo que el bridge **no** hace, por contrato explícito: (a) no genera
telemetría propia (los sensores `system` del Pi son responsabilidad del
firmware principal,
[`firmware-pi5-design.md §4.3`](./firmware-pi5-design.md#43-subsistemas-internos));
(b) no es bidireccional en V1 — los comandos hacia nodos LoRa quedan
fuera del scope por la limitación de duty-cycle EU868 y la ventana RX
corta del nodo Class A
([`hardware-spec.md §6.4`](./hardware-spec.md#64-comandos-hacia-el-campo));
(c) **no implementa LoRaWAN** — la trama es propietaria y minimalista
([`hardware-spec.md §6.3`](./hardware-spec.md#63-dx-lr02--trama-lora-entre-nodo-y-gateway));
(d) no descifra payloads (el cifrado AES-128-GCM por org es trabajo
futuro, [`hardware-spec.md §8`](./hardware-spec.md#8-seguridad-y-multi-tenancy)).

---

## 2. Rol en la arquitectura

```
┌──────────────── Nodo LoRa remoto (a batería) ───────────────┐
│  XIAO ESP32-C3                                                │
│  + BME280 (I²C)                                               │
│  + DX-LR02 (UART)                                             │
│  Trama propietaria §6.3 (binaria, 41 B con BME280)            │
└────────────────────────────┬─────────────────────────────────┘
                             │
                             │ Radio LoRa 868/915 MHz,
                             │ SF9/BW125, ~5 km LOS
                             ▼
┌──────────────── Pi 5 (role=backup o multipurpose) ──────────┐
│                                                              │
│   DX-LR02 ──UART /dev/ttyAMA0 115200 8N1── ┐                 │
│   GPIO23 ↔ M0   GPIO24 ↔ M1   GPIO25 ↔ AUX │                 │
│                                            ▼                 │
│   ┌──────── agroflow-edge.service (asyncio) ──────────┐      │
│   │                                                    │      │
│   │   main.py ── crea task lora_bridge_loop()  ◄──────┼── §4.4 firmware
│   │       │                                            │      │
│   │       ▼                                            │      │
│   │   ┌────────────────── lora_bridge ──────────────┐ │      │
│   │   │  receive_lora_frames   (UART → queue)        │ │      │
│   │   │  process_frames        (decode, resolve)     │ │      │
│   │   │  drain_outbox          (resilience)          │ │      │
│   │   │  publish_link_metrics  (1/h)                 │ │      │
│   │   └──────────────────┬──────────────────────────┘ │      │
│   │                      │ publish_json()              │      │
│   │                      ▼                              │      │
│   │            MqttClient (compartido con              │      │
│   │            heartbeat / system / command)            │      │
│   └────────────────────────┬──────────────────────────┘      │
│                            │                                  │
└────────────────────────────┼─────────────────────────────────┘
                             │ TLS MQTT 8883 (WAN) / 1883 (LAN)
                             ▼
                  Mosquitto del backend
                  └─► subscriber → telemetry_readings
```

**Decisión de arranque (no es un binario aparte).** El bridge se
distribuye como una **task `asyncio`** dentro del proceso
`agroflow-edge.service`, **no** como un servicio systemd independiente.
Razones:

- Un solo systemd unit por Pi → operación más simple
  (`systemctl status agroflow-edge` cubre todo).
- Comparte el `MqttClient` con `heartbeat_loop` y los sensores de
  sistema — un solo socket TLS al broker, una sola sesión Mosquitto
  contra una sola línea ACL.
- Comparte el pipeline de logging estructurado (structlog → journald)
  y el `/metrics` Prometheus.
- El switching por `device_role` ya está cableado en `main.py`
  ([`firmware-pi5-design.md §9.1`](./firmware-pi5-design.md#91-mainpy)):
  cuando `device_role ∈ {backup, multipurpose}` y
  `lora_bridge_enabled=true`, `main.py` añade `lora_bridge_loop(mqtt,
  config)` al `asyncio.gather(...)`.

Excepción descartada: extraer el bridge a un servicio independiente
con su propio broker MQTT local (estilo "bridge MQTT-to-MQTT"). Añade
una pieza más para mantener y duplica las credenciales del broker; no
aporta ningún beneficio operativo en V1.

---

## 3. Hardware setup — DX-LR02 conectado a la Pi 5

### 3.1 Cableado físico (idem [`hardware-spec.md` Anexo A](./hardware-spec.md#anexo-a--cheat-sheet-de-conexionado))

```
Pi 5  GPIO14 (TXD0, pin 8)  ────── DX-LR02 RX
Pi 5  GPIO15 (RXD0, pin 10) ────── DX-LR02 TX
Pi 5  GND   (pin 6)         ────── DX-LR02 GND
Pi 5  5V    (pin 2)  o 3V3  ────── DX-LR02 VCC   (admite 3.3–5.5 V)
Pi 5  GPIO23 (pin 16)       ────── DX-LR02 M0   (selector modo bit 0)
Pi 5  GPIO24 (pin 18)       ────── DX-LR02 M1   (selector modo bit 1)
Pi 5  GPIO25 (pin 22)       ────── DX-LR02 AUX  (busy flag, salida)
```

Notas operativas:

- **UART por defecto en la Pi 5 es `/dev/ttyAMA0`** una vez deshabilitado
  el agetty de consola (`sudo raspi-config nonint do_serial 2`).
  El stub V1 ya reserva ese path
  ([`firmware-pi5-design.md §11.2`](./firmware-pi5-design.md#112-lora_bridgepy-stub-v1)).
- Si la Pi tiene varios UARTs reasignados, el path puede ser
  `/dev/ttyAMA10` (Pi 5 expone UART2 también en GPIO0/1). Documentado
  como override por env `AGROFLOW_LORA_UART_DEV` (no presente en V1;
  se añade en V2 al `.env.example`).
- La Pi 5 tolera 3.3V → 5V en GPIO sólo en una dirección. El DX-LR02
  envía 3.3V por TX (compatible con GPIO15), pero si se elige
  alimentarlo a 5V, **no** subir M0/M1/AUX a 5V — la Pi los lee como
  3.3V y se daña. Alternativa segura: alimentar DX-LR02 a 3.3V y
  asunto cerrado.

### 3.2 Modo operativo del DX-LR02 — decisión

El módulo soporta dos modos relevantes para este caso:

| Modo | M1 | M0 | Comportamiento |
|---|---|---|---|
| Transparente | 0 | 0 | Bytes UART ↔ radio sin estructura; máximo throughput, mínima latencia. |
| AT (config) | 1 | 0 | Comandos `AT+...` por UART; cambia parámetros radio. |
| WOR (wake-on-radio) | 0 | 1 | Modo bajo consumo, no aplica al gateway (siempre alimentado). |
| Sleep | 1 | 1 | No aplica. |

**Recomendación a fijar como contrato:** modo **transparente** para
operación, con una pasada transitoria por **modo AT al boot** para
fijar parámetros radio y guardarlos en la flash interna del DX-LR02
(`AT+SAVE`). A partir del segundo boot, si los parámetros ya están
correctos, la fase AT termina antes (lectura + comparación + sólo
`AT+SAVE` si cambian).

Justificación: el throughput sostenido del gateway depende de **no**
añadir latencia AT a cada paquete; AT-mode añade decenas de ms por
comando y obliga a un protocolo de comandos que la radio no necesita
una vez configurada. La configuración por boot es ~200 ms de retraso
una sola vez.

### 3.3 Parámetros radio a fijar al boot

| Parámetro | Valor | Justificación |
|---|---|---|
| Frecuencia | `915 MHz` (Americas) ó `868 MHz` (EU) | Configurable por env `AGROFLOW_LORA_FREQ_MHZ`; depende del país de despliegue. Documentado en [`hardware-spec.md §3.5`](./hardware-spec.md#35-dx-lr02--lora-asr6601-868915-mhz). |
| Spreading Factor (SF) | `9` | Balance alcance/airtime: ~5 km LOS y ~165 ms de airtime para 41 B (trama BME280 típica). SF7 reduce alcance a ~1 km; SF12 satura duty cycle en EU868. |
| Bandwidth (BW) | `125 kHz` | Estándar LoRaWAN-like, máxima compatibilidad y mejor inmunidad a doppler/temperatura que 250 kHz. |
| Coding Rate (CR) | `4/5` | Mínima redundancia → máximo throughput. Subir a `4/8` sólo si se detecta corrupción frecuente en el campo (drop por CRC > 5 %). |
| TX Power | `14 dBm` por defecto, hasta `22 dBm` si el alcance no basta | 14 dBm es el balance térmico recomendado para el ASR6601 sin disipador. 22 dBm requiere validar §12. |
| UART baud | `115200` | Throughput suficiente para SF9 (~5 KB/s del lado aire). Baud más bajos generan backpressure en bursts. |
| Address / Network ID | configurable por org | `AT+ADDR` y `AT+NETID` para aislar tráfico entre orgs en una misma frecuencia. |

### 3.4 Secuencia de boot del bridge (pseudocódigo)

```
async def configure_dx_lr02_at_boot(serial_port, gpio, config):
    log = get_logger("lora_bridge.bootstrap")

    // 1. Entrar a modo AT (M1=HIGH, M0=LOW)
    gpio.set(M1=HIGH, M0=LOW)
    await wait_for_aux_high(gpio, timeout_s=2)        // módulo listo

    // 2. Probar conexión
    if not at_ping(serial_port, retries=3):
        log.error("dx_lr02_no_response_to_at")
        raise BridgeBootError("module unreachable; check wiring + voltage")

    // 3. Leer config actual; sólo escribir lo que difiera
    current = at_query_all(serial_port)
    desired = {
        "FREQ":   config.lora_freq_mhz,    // p.ej. 915.0
        "SF":     9,
        "BW":     125,
        "CR":     "4/5",
        "POWER":  config.lora_tx_power_dbm,  // 14 o 22
        "ADDR":   config.lora_address,
        "NETID":  config.lora_netid,
        "UART":   115200,
    }
    diffs = compute_diff(current, desired)
    for key, value in diffs.items():
        ok = at_set(serial_port, key, value, retries=3)
        if not ok:
            raise BridgeBootError(f"failed to set {key}={value}")

    if diffs:
        at_save(serial_port)                          // persistir en flash
        log.info("dx_lr02_config_updated", changes=diffs)
    else:
        log.info("dx_lr02_config_unchanged")

    // 4. Salir a modo transparente (M0=LOW, M1=LOW)
    gpio.set(M0=LOW, M1=LOW)
    await wait_for_aux_high(gpio, timeout_s=2)
    log.info("dx_lr02_ready_transparent_mode")
```

### 3.5 Errores conocidos del módulo a tolerar

| Síntoma | Causa probable | Reacción del bridge |
|---|---|---|
| `AT` no contesta en boot | VCC bajo (<3.0V), TX/RX invertidos, GPIO no exporta UART | 3 reintentos con 5 s entre cada uno; si fallan todos, levantar `BridgeBootError`, marcar bridge `degraded`, publicar log `lora_bridge_boot_failed`. El resto del firmware sigue vivo. |
| AUX nunca baja a HIGH | Pin AUX no conectado o nivel lógico incorrecto | Timeout de `wait_for_aux_high`; loggear y continuar best-effort (no es fatal — sólo perdemos backpressure). Métrica `lora_aux_unreliable_total`. |
| Buffer UART desborda en bursts | Recepción concurrente de varios nodos sin gap | Leer en chunks pequeños, vaciar buffer (`serial_port.reset_input_buffer()`) cada N ms si la cola interna está saturada; métrica `lora_uart_overflow_total`. |
| Frames cortos / truncados | Colisión radio o paquete partido por radio module | Validar tamaño esperado por `n`; drop con métrica `lora_frames_dropped_total{reason="truncated"}`. |
| Temperatura del ASR6601 > 70 °C a 22 dBm sostenido | Sin disipador en operación radio agresiva | Detección no implementable sin sensor externo; ver §12.6 (validar con cámara térmica). |

---

## 4. La trama LoRa propietaria — especificación canónica

Esta es la sección más crítica del documento: cualquier discrepancia
con el firmware del nodo emisor causa corrupción silenciosa. Versiona
explícitamente con el byte `ver` para soportar evolución sin romper la
flota desplegada.

### 4.1 Estructura completa (versión `0x01`, little-endian)

| Offset | Tamaño (B) | Campo | Tipo | Descripción |
|---|---|---|---|---|
| 0 | 1 | `ver` | `uint8` | Versión de trama. `0x01` para V1. Si el bridge recibe un valor desconocido → drop + log (`lora_frame_unknown_version`). |
| 1 | 1 | `type` | `uint8` | Tipo de mensaje. `0x01` = reading; `0x02` = heartbeat; `0x03` = alert. Resto reservado para futuro (`0x04..0xFF`). |
| 2 | 8 | `device_serial` | `bytes` | Primeros 8 bytes del `SHA-256` del serial canónico del nodo (p.ej. `SHA256("xiao-PE-0001").digest()[:8]`). Determinístico, irreversible, suficientemente único para 200 nodos por org. |
| 10 | 4 | `ts` | `uint32 LE` | Epoch seconds UTC. Si el nodo no tiene reloj sincronizado, envía `0` y el bridge rellena con `received_at`, marcando `q=2` (alineado con [`data-model-spec.md §7.6`](./data-model-spec.md#76-tabla-de-quality_flag-canónica)). |
| 14 | 1 | `n` | `uint8` | Número de tuplas que siguen. Para BME280 = `3` (T, HR, P). Máx 16 por trama (cap por airtime SF9). |
| 15 | `n × 8` | `tuples` | `bytes` | Cada tupla: `4 B sensor_id_hash (uint32 LE)` + `4 B value (float32 IEEE-754 LE)`. |
| `15 + 8n` | 2 | `crc16` | `uint16 LE` | CRC-16/CCITT (polinomio `0x1021`, init `0xFFFF`, no reflejar, XorOut `0x0000`) sobre bytes `[0 .. N-2]`. |

**Tamaño total para BME280 (n=3):** `1 + 1 + 8 + 4 + 1 + 24 + 2 =
41 B`. Esto cabe holgadamente en un payload LoRa con SF9/BW125
(~115 B útiles), con margen para futuras extensiones.

### 4.2 Algoritmos canónicos

**`device_serial` (hash):**

```
device_serial_hash = sha256(serial_str.encode("utf-8")).digest()[:8]
// p.ej. serial_str = "xiao-PE-0001"
//      device_serial_hash = bytes.fromhex("b2c5e0c54d2f8a3b")
```

- Determinístico, irreversible, **independiente del fabricante**
  (no usa el `hardware_uid` de [`data-model-spec.md §6.1`](./data-model-spec.md#61-hardware_uid--el-identificador-físico)
  porque no todos los nodos pueden leer su `hardware_uid` con
  precisión; el `serial` canónico sí lo sabe el firmware desde el
  `.env` del nodo).
- Probabilidad de colisión a 200 nodos por org: ~10⁻¹². A 1 M nodos
  globales sigue siendo despreciable (~10⁻⁷). No requiere mitigación
  en V1.

**`sensor_id_hash`:**

```
sensor_id_hash = int.from_bytes(sha256(sensor_uuid.bytes).digest()[:4], "little")
// uint32 LE serializable directamente al wire
```

- 4 bytes ofrecen 2³² combinaciones → colisiones esperadas a 65 K
  sensores (paradoja del cumpleaños). Estrategia de colisión: si el
  bridge encuentra que un `(device_serial_hash, sensor_id_hash)` mapea
  a más de un sensor en su cache → **drop con log
  `lora_hash_collision`** y métrica
  `lora_frames_dropped_total{reason="hash_collision"}`. Por contrato
  del backend, todos los sensores de un mismo device tienen
  `sensor_uuid` único, así que la colisión sólo es problemática si dos
  sensores **del mismo nodo** colisionan — improbabilísimo para los
  3 sensores de un BME280.

**CRC-16/CCITT:**

- Polinomio: `0x1021`
- Init: `0xFFFF`
- Reflect input / output: **no**
- XorOut: `0x0000`
- Implementación: `crcmod` (PyPI) o `crc-itu` (~10 líneas Python
  estándar). No usar la variante reflejada (`KERMIT` / `0x8408`) —
  resulta en valores distintos para los mismos bytes.

### 4.3 Tipos de mensaje y mapeo a MQTT

#### `type = 0x01` — reading

Una tupla decodificada = **un mensaje MQTT independiente** en el
tópico canónico ([`backend-blueprint.md §9.1`](./backend-blueprint.md#91-jerarquía-de-topics)):

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading
```

Payload JSON:

```json
{
  "ts": <ts del frame, o received_at si ts==0>,
  "v":  <value float decodificado>,
  "u":  "<unit del sensor_type resuelto desde la cache>",
  "q":  0     // o 2 si ts==0 (reloj no sincronizado)
}
```

QoS 0, retain `false`
([`backend-blueprint.md §9.2`](./backend-blueprint.md#92-qos-y-retain)).
Una trama con `n=3` se traduce en 3 publicaciones.

#### `type = 0x02` — heartbeat

```
agroflow/<orgId>/<deviceId>/heartbeat
```

Payload del nodo LoRa (compacto, sin `ip`/`free_heap_b` por
restricciones de tamaño de la trama):

```json
{
  "ts": <ts>,
  "uptime_s": <uint32 codificado en la tupla 0>,
  "fw":       "<derivado del cache del device si se conoce, o '?' >",
  "ip":       null,
  "rssi":     <rssi LoRa del paquete recibido, lo añade el bridge>,
  "free_heap_b": <uint32 codificado en la tupla 1>,
  "reset_reason": "<derivado del byte type-extra si está presente>"
}
```

El bridge **enriquece** con `rssi` (mediable en el DX-LR02 vía
`AT+RSSI` o registro local de la última recepción) y con el `fw` que
conoce del cache (cargado del backend al claim). Esto mantiene la
consistencia con el contrato canónico del heartbeat
([`data-model-spec.md §7.5`](./data-model-spec.md#75-heartbeats-y-telemetría-de-salud-todos)).

#### `type = 0x03` — alert

```
agroflow/<orgId>/<fieldId>/<zoneId>/alert
```

QoS 1 (con entrega garantizada — alineado con
[`backend-blueprint.md §9.2`](./backend-blueprint.md#92-qos-y-retain)).
Para alertas críticas del nodo: batería <10 %, sensor desconectado,
brown-out detectado. Payload mínimo:

```json
{
  "ts": <ts>,
  "severity": "<derivado del byte severity de la trama: low|med|high>",
  "category": "<derivado del byte category: battery_low|sensor_disconnect|brown_out|...>",
  "message":  "<string vacío en V1; futuro: traducción por código>",
  "data": { "rssi_dbm": <rssi del paquete recibido por el bridge> }
}
```

### 4.4 Casos límite a manejar (contrato)

| Caso | Detección | Respuesta |
|---|---|---|
| CRC inválido | `crc_computed != crc_received` | Drop silencioso; log `lora_frame_crc_invalid` a nivel `warning`; métrica `lora_frames_dropped_total{reason="crc"}`. Se loguea **cada** frame inválido — única manera de detectar firmware mal compilado en el campo ([`hardware-spec.md §9`](./hardware-spec.md#9-operación-observabilidad-y-mantenimiento)). |
| `ver` desconocido | `frame[0] not in {0x01}` | Drop; log con el byte exacto (puede ser firmware nuevo en flight); métrica `lora_frames_dropped_total{reason="unknown_version"}`. |
| `device_serial` desconocido en cache local | miss en `devices_cache` | Lookup al backend `GET /v1/devices?serial_hash=<hex>` (ver §11); cachear resultado (también el 404 por 60 s para evitar martillazo); si 404, drop con métrica `lora_frames_dropped_total{reason="unknown_serial"}`. |
| `n > 16` | `frame[14] > 16` | Drop; **alerta** de probable bug de firmware (no debería pasar nunca); métrica `lora_frames_dropped_total{reason="n_too_large"}`. |
| `ts` muy lejano del reloj actual | `abs(ts - now) > 86400` | Publicar igual pero con `q=2` (sospecha de reloj corrupto). Métrica `lora_frames_with_skewed_ts_total`. Por el contrato de [`data-model-spec.md §7.6`](./data-model-spec.md#76-tabla-de-quality_flag-canónica), `q=2` significa "reloj no sincronizado, `ts` puesto por backend"; aquí el bridge usa `received_at` en lugar del `ts` del nodo. |
| Frame truncado | `len(buffer) < 15 + 8n + 2` | Drop; log con tamaño recibido para diagnóstico; métrica `lora_frames_dropped_total{reason="truncated"}`. |
| `(device_serial_hash, sensor_id_hash)` mapea a >1 sensor | Cache devuelve >1 fila | Drop con log `lora_hash_collision`; métrica `lora_frames_dropped_total{reason="hash_collision"}`. Caso patológico — requiere intervención manual (rotar serial del nodo). |

---

## 5. Cache local de mapeo (SQLite)

El bridge mantiene un cache SQLite en
**`/opt/agroflow-edge/var/lora_cache.db`** (consistente con el
runtime del firmware, [`firmware-pi5-design.md §12.2`](./firmware-pi5-design.md#122-script-installsh-pseudocódigo))
para resolver `device_serial_hash → (org_id, field_id, zone_id,
device_id)` y `(device_serial_hash, sensor_id_hash) → (sensor_id,
sensor_type, unit)` **sin consultar al backend en cada paquete**.

### 5.1 Esquema mínimo

```sql
CREATE TABLE IF NOT EXISTS devices_cache (
  device_serial_hash  BLOB    PRIMARY KEY,   -- 8 bytes del SHA-256 del serial
  org_id              TEXT    NOT NULL,
  field_id            TEXT    NOT NULL,
  zone_id             TEXT    NOT NULL,
  device_id           TEXT    NOT NULL,
  fw                  TEXT    NULL,           -- para enriquecer heartbeats
  cached_at           INTEGER NOT NULL        -- epoch seconds
);

CREATE TABLE IF NOT EXISTS sensors_cache (
  device_serial_hash  BLOB    NOT NULL,
  sensor_id_hash      INTEGER NOT NULL,       -- uint32 LE convertido a int
  sensor_id           TEXT    NOT NULL,
  sensor_type         TEXT    NOT NULL,       -- p.ej. "air_temperature"
  unit                TEXT    NOT NULL,       -- p.ej. "°C"
  cached_at           INTEGER NOT NULL,
  PRIMARY KEY (device_serial_hash, sensor_id_hash)
);

CREATE TABLE IF NOT EXISTS unknown_serials_cache (
  device_serial_hash  BLOB    PRIMARY KEY,
  cached_at           INTEGER NOT NULL       -- 404 cacheado por 60 s
);

CREATE INDEX IF NOT EXISTS ix_devices_cache_cached_at
  ON devices_cache(cached_at);
CREATE INDEX IF NOT EXISTS ix_sensors_cache_cached_at
  ON sensors_cache(cached_at);
```

### 5.2 Política de cache

| Aspecto | Política |
|---|---|
| TTL "happy path" | 10 min. Tras vencerse, se re-consulta al backend en background al siguiente uso. Mientras tanto, se sirve la entrada cacheada (cache stale-but-usable). |
| TTL de "404 cacheado" | 60 s. Si el backend dice "este serial no existe", se cachea la **ausencia** por 60 s para evitar martillarlo si un nodo no claimeado emite 100 paquetes/min. |
| Refill al boot | Opcional pero recomendado: `GET /v1/devices?transport=lora&org_id=<self.org>` para precargar todos los nodos LoRa de la org. Reduce latencia en los primeros paquetes y robustece arranques con backend caído (cache vive en disco). Activable con `AGROFLOW_LORA_PRECACHE_ON_BOOT=true`. |
| Invalidación explícita | Si el backend devuelve 404 para un serial **previamente cacheado** (nodo desclamado), eliminar entrada de `devices_cache` y todas las filas asociadas de `sensors_cache`. |
| Persistencia | Cache vive en disco; sobrevive a reinicios del firmware (importante en zonas con WAN intermitente). |
| Recuperación de corrupción | Si SQLite reporta error al abrir (`SQLITE_CORRUPT`), eliminar el archivo y reconstruir desde backend al boot. Log `lora_cache_rebuilt` a nivel `warning`. |

### 5.3 Concurrencia

El bridge corre dentro del event loop de `asyncio`; el módulo
`sqlite3` de stdlib bloquea por defecto. Para no bloquear el loop en
queries, **envolver los accesos en `asyncio.to_thread(...)`** (Python
3.9+) o usar `aiosqlite` si ya está en `requirements.txt`. Sin esta
precaución, una query lenta congela `receive_lora_frames` y se pierden
paquetes.

---

## 6. Store-and-forward para resiliencia

Cuando el bridge pierde la conexión MQTT (broker caído, WAN cortada)
pero **sigue recibiendo paquetes LoRa**, los acumula en una cola local
SQLite y los republica al recuperar conectividad. Sin esto, las
ventanas de WAN intermitente típicas del entorno rural (ver
[`firmware-pi5-design.md §13`](./firmware-pi5-design.md#13-decisiones-a-validar-con-hardware-real))
causan pérdida de telemetría irrecuperable — el nodo LoRa a batería no
retransmite por design (su firmware es fire-and-forget).

### 6.1 Tabla `outbox`

Archivo: **`/opt/agroflow-edge/var/lora_outbox.db`** (SQLite separado
del cache para que la corrupción de uno no destruya el otro).

```sql
CREATE TABLE IF NOT EXISTS outbox (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  topic        TEXT    NOT NULL,
  payload      TEXT    NOT NULL,       -- JSON serializado
  qos          INTEGER NOT NULL,       -- 0 o 1
  retain       INTEGER NOT NULL,       -- 0 o 1 (boolean)
  enqueued_at  INTEGER NOT NULL        -- epoch seconds del frame original
);

CREATE INDEX IF NOT EXISTS ix_outbox_enqueued
  ON outbox(enqueued_at);
```

### 6.2 Política

| Aspecto | Política |
|---|---|
| Capacidad máxima | **10 000 entradas**. Al llegar al límite: drop FIFO (los más viejos) y emisión de métrica `lora_outbox_dropped_total`. Justificación: 10 nodos × 12 tramas/hora × 3 tuplas = 360 publicaciones/hora; 10 000 entradas cubren ~27 horas sin conectividad para una flota mediana, lo que cubre WAN nocturnas. |
| Drenado | Al detectar reconexión MQTT (callback `on_connect` del paho), arrancar `drain_outbox()`: leer en lotes de 100, publicar respetando el `qos` original, eliminar al éxito. **Si una publicación falla, parar el drenado** (no perder orden temporal de la cola). |
| Backpressure | Si la cola supera **1 000 entradas** (10 % de capacidad), el bridge reduce su tasa de procesamiento LoRa: drop con métrica `lora_backpressure_drop_total` y log cada 60 s (no por frame para no inundar journald). Evita colapsar la SD card de la Pi. |
| Disco lleno | Si `df` reporta `<100 MiB` libres en `/`, detener acumulación, publicar un `alert` urgente y loguear. Recuperación manual. |
| Orden temporal | Drenado en orden de `enqueued_at ASC` para preservar la temporalidad de la telemetría (importante para reglas de riego que comparan ventanas). |

### 6.3 Interacción con QoS

- Tramas `reading` (QoS 0): la pérdida tras drop FIFO es **aceptable**
  por contrato del blueprint (volumen alto, pérdidas ocasionales OK).
- Tramas `alert` (QoS 1): el drop FIFO bajo presión es **menos
  deseable**; mitigación: al hacer FIFO, **prefiere descartar tramas
  QoS 0** antes que QoS 1. Pseudocódigo de la política de drop:

```
def evict_one(outbox):
    // Preferir QoS 0 antes que QoS 1
    row = outbox.fetch_oldest(qos=0)
    if row is None:
        row = outbox.fetch_oldest()        // fallback: lo más viejo
    outbox.delete(row.id)
    metrics.lora_outbox_dropped_total.inc(labels={"qos": str(row.qos)})
```

---

## 7. Arquitectura interna del bridge

### 7.1 Flujo principal (pseudocódigo)

> **Importante:** lo que sigue **no es código Python ejecutable**. Es
> estructural: nombres de funciones, parámetros, orden. Mismo estilo
> que [`firmware-pi5-design.md §9`](./firmware-pi5-design.md#9-pseudocódigo-del-flujo-principal).

```
async def lora_bridge_loop(mqtt, config):
    log = get_logger("lora_bridge")

    // 1. Init hardware
    gpio = init_gpio(M0=23, M1=24, AUX=25)
    serial_port = open_serial(
        path=config.lora_uart_dev,      // default "/dev/ttyAMA0"
        baud=115200,
        timeout_s=0.1,
    )
    try:
        await configure_dx_lr02_at_boot(serial_port, gpio, config)
    except BridgeBootError as e:
        log.error("lora_bridge_boot_failed", error=str(e))
        // No matar el firmware entero — sólo este subsistema queda degradado.
        await asyncio.sleep_forever()        // o reintentos espaciados (1 h)

    // 2. Init persistencia
    cache  = LoraCache(path="/opt/agroflow-edge/var/lora_cache.db")
    outbox = LoraOutbox(path="/opt/agroflow-edge/var/lora_outbox.db")

    if config.lora_precache_on_boot:
        api = BackendClient.from_config(config)
        try:
            await cache.refill_from_backend(api, transport="lora",
                                            org_id=config.org_id)
        except Exception as e:
            log.warning("lora_cache_refill_failed", error=str(e))
            // Seguimos con el cache que haya (puede estar vacío).

    // 3. Sub-tasks paralelas; asyncio.gather las supervisa
    frame_queue = asyncio.Queue(maxsize=512)
    tasks = [
        receive_lora_frames(serial_port, frame_queue),
        process_frames(frame_queue, cache, mqtt, outbox, config),
        drain_outbox(outbox, mqtt),
        publish_link_metrics(serial_port, mqtt, config, interval_s=3600),
    ]
    await asyncio.gather(*tasks, return_exceptions=False)
```

### 7.2 `receive_lora_frames(serial_port, frame_queue)`

Loop infinito leyendo del puerto UART y empaquetando frames completos:

- En modo transparente, el DX-LR02 entrega el payload tal cual lo
  recibió la radio. Hay **dos heurísticas** posibles para delimitar
  frames:
  1. **Timeout entre bytes** (>50 ms sin más datos → cierra frame
     actual). Funciona bien si los nodos no envían back-to-back.
  2. **Parseo por longitud:** leer `ver`, `type`, validar, leer 8 B
     de serial, 4 B de ts, 1 B de `n`, luego `8n + 2` bytes
     restantes. Más robusto en bursts. **Recomendado.**
- Validar tamaño antes de enqueueing; si `n > 16`, descartar bytes
  hasta encontrar nuevo `ver=0x01` (re-sync).
- Si `frame_queue.full()`, drop con métrica
  `lora_frame_queue_overflow_total` (señal de que `process_frames` no
  drena suficiente rápido — probablemente backend caído).

### 7.3 `process_frames(frame_queue, cache, mqtt, outbox, config)`

Consume del queue una a una:

1. Validar CRC. Si falla → drop + métrica.
2. Parsear estructura. Si falla (truncado, `n>16`, `ver` desconocido)
   → drop + métrica.
3. Resolver `device_serial_hash` vía `cache` con miss → backend.
4. Para cada tupla: resolver `sensor_id_hash` vía `cache` con miss
   → backend. Si miss persiste → drop tupla individual (no toda la
   trama).
5. Para cada tupla resuelta: construir JSON, calcular `topic`,
   intentar `mqtt.publish_json(...)`. Si MQTT está desconectado o
   `publish` lanza → `outbox.enqueue(topic, payload, qos, retain,
   enqueued_at)`.
6. Para `type=heartbeat`: enriquecer con `rssi` (leído del último
   `AT+RSSI` o registro del módulo) y `fw` (del cache).

### 7.4 `drain_outbox(outbox, mqtt)`

Activado por callback `mqtt.on_connect`. Loop:

```
async def drain_outbox(outbox, mqtt):
    while True:
        await mqtt.wait_for_connect()
        log.info("outbox_drain_starting", size=outbox.size())
        while outbox.size() > 0:
            batch = outbox.peek(limit=100)
            for row in batch:
                try:
                    await mqtt.publish_raw(
                        topic=row.topic,
                        payload=row.payload,
                        qos=row.qos,
                        retain=bool(row.retain),
                    )
                    outbox.delete(row.id)
                except MqttPublishError:
                    log.warning("outbox_drain_paused",
                                remaining=outbox.size())
                    break        // pausa hasta próximo on_connect
        await asyncio.sleep(30)  // chequeo periódico aunque no haya reconexión
```

### 7.5 `publish_link_metrics(serial_port, mqtt, config, interval_s=3600)`

Una vez por hora (o al cambio de parámetros radio):

- Levanta temporalmente a modo AT (con cuidado de no perder paquetes
  in-flight: lee buffer UART residual antes).
- Lee métricas: RSSI último paquete, SNR, frames TX/RX/dropped,
  duty-cycle usado en la última hora.
- Vuelve a modo transparente.
- Publica al sensor `lora_link` (JSON) y opcionalmente a `rssi`,
  `snr`, `lora_duty_cycle` con el contrato de
  [`data-model-spec.md §7.4`](./data-model-spec.md#74-dx-lr02-lora-asr6601--telemetría-de-radio):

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

Tópico: `agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading` con
`<sensorId>` = el sensor `lora_link` del **propio gateway**
(no es de los nodos remotos; es telemetría del DX-LR02 local).

---

## 8. ACLs especiales del gateway en Mosquitto

El gateway **publica en nombre de muchos dispositivos LoRa**, no sólo
de sí mismo. La ACL estándar (`dev_<deviceId>` con permisos sólo para
sus propios tópicos) **no** aplica. Se necesita una ACL ampliada,
documentada en
[`hardware-spec.md §7.5`](./hardware-spec.md#75-acls-de-mosquitto--soportar-gateway-delegado):

```
# ACL del gateway LoRa: puede publicar en nombre de cualquier device
# de su org, en cualquier field/zone/sensor.
user gw_<gatewayId>
topic write agroflow/<orgId>/+/+/+/reading
topic write agroflow/<orgId>/+/heartbeat
topic write agroflow/<orgId>/+/log
topic write agroflow/<orgId>/+/+/alert
topic readwrite agroflow/<orgId>/+/+/+/state
topic read agroflow/<orgId>/+/+/+/command
```

### 8.1 Generación de la ACL

Esto se inserta en `infra/mosquitto/acl` cuando se hace claim del
gateway. **Acción pendiente para el backend** (documentar como TODO,
no implementar aquí — el bridge no debe tocar el backend):

> **TODO backend** (~20 LoC). En
> `src/agroflow/modules/devices/provisioning_service.py::claim(...)`:
> detectar si el `template.device_kind == 'gateway'` (campo del
> catálogo `device_templates`,
> [`data-model-spec.md §4`](./data-model-spec.md#4-catálogo-de-modelos-de-hardware-device_templates))
> o equivalentemente si `device.role in ('backup', 'multipurpose')` y
> `template.peripherals` incluye `'dx-lr02'`, y en ese caso generar la
> ACL ampliada (prefix `gw_` en `mqtt_username` y las líneas de
> arriba) en lugar de la estándar. La regeneración del archivo
> `infra/mosquitto/acl` y el reload de Mosquitto siguen el mismo
> camino que la rotación de credenciales (ver
> [`notas-pre-hardware.md`](../notas-pre-hardware.md) sobre la
> limitación actual del flujo Fly.io).

### 8.2 Username convention

- Devices regulares: `dev_<device_id_hex[:12]>` (existente).
- Gateways LoRa: `gw_<device_id_hex[:12]>`.

Esto facilita a un operador identificar qué tipo de cliente está
publicando sólo por el log del broker. El bridge **no genera** el
username — lo recibe del backend en el flujo de claim y lo carga
desde `AGROFLOW_MQTT_USERNAME` (mismo env existente,
[`firmware-pi5-design.md §7.4`](./firmware-pi5-design.md#74-esquema-del-env)).

### 8.3 Rotación

Idéntica a la de cualquier device (ver `notas-pre-hardware.md`
sección (a) del Día 5). Las consideraciones son las mismas: el
endpoint `POST /v1/devices/{id}/rotate-credentials` no sincroniza el
broker automáticamente en entornos managed; rotación operativa
manual.

---

## 9. Manejo de errores y resiliencia

Tabla de escenarios y respuestas (consistente con el estilo de
[`firmware-pi5-design.md §10`](./firmware-pi5-design.md#10-manejo-de-errores-y-resiliencia)):

| Escenario | Detección | Respuesta del bridge |
|---|---|---|
| **UART error temporal** (timeout, busy del kernel) | `serial.SerialException` con timeout | Reintentar lectura; log a nivel `debug` (no inundar); métrica `lora_uart_errors_total`. |
| **DX-LR02 no responde a AT al boot** | `at_ping` falla 3 veces | Marcar bridge `degraded`; publicar log `lora_bridge_boot_failed`; dormir indefinidamente (o reintentar boot cada 1 h). El resto del firmware (heartbeat, sensores system) sigue vivo. |
| **Buffer UART overflow** | `serial_port.in_waiting > N_buffer_high` | Vaciar buffer (`reset_input_buffer()`), log `warning`, métrica `lora_uart_overflow_total`. |
| **CRC inválido en frame** | `crc_computed != crc_received` | Drop silencioso pero **contar** en métrica (`{reason="crc"}`). |
| **Frame con `device_serial` desconocido** | miss en cache + 404 backend | Cachear ausencia 60 s; drop subsecuentes silenciosamente; métrica `{reason="unknown_serial"}`. |
| **Backend no responde** (lookup miss) | `httpx.ConnectError` / timeout | Cachear ausencia 60 s (evitar martillazo); retry exponencial 1→60 s desde la próxima necesidad; log `lora_backend_unreachable`. |
| **Cache SQLite corrupto** | `sqlite3.DatabaseError` al abrir | Eliminar archivo, reconstruir desde backend al boot; log `lora_cache_rebuilt` a nivel `warning`. |
| **MQTT desconectado** | callback `on_disconnect` | Enqueue todo en `outbox`; intentar reconectar con backoff exponencial (delegado al `MqttClient.connect_with_retry` del firmware base). |
| **`outbox` SQLite llena** (>10 000) | `SELECT COUNT(*) > 10000` | Drop FIFO (prefiriendo QoS 0); métrica `lora_outbox_dropped_total{qos}`; log `warning` cada 60 s. |
| **Disco lleno** (`disk_free < 100 MiB`) | `os.statvfs("/")` | Detener acumulación en outbox; publicar alert urgente al broker (si está conectado); log a nivel `error`. |
| **Reloj del Pi desincronizado** (NTP no convergido) | `time.time() vs ntplib` o flag de `chrony` | Continuar; los `ts=0` del nodo se rellenan con `received_at` y `q=2` (el Pi sigue siendo más fiable que el XIAO a batería). |
| **Sub-task crash** (excepción no controlada) | `asyncio.gather` con `return_exceptions=False` | El error sube a `main.py`, que matará el proceso. Systemd reinicia el servicio (política `Restart=on-failure`). Log de stack trace para diagnóstico. |

---

## 10. Métricas Prometheus a exponer

El bridge contribuye métricas al `/metrics` que el firmware principal
ya planea exponer (consistente con
[`backend-blueprint.md §16.2`](./backend-blueprint.md#162-métricas)).
Convive con las métricas base del firmware, sin necesidad de un
endpoint propio.

| Métrica | Tipo | Labels | Descripción |
|---|---|---|---|
| `lora_frames_received_total` | counter | `type` ∈ {`reading`, `heartbeat`, `alert`} | Frames decodificados correctamente. |
| `lora_frames_dropped_total` | counter | `reason` ∈ {`crc`, `unknown_serial`, `unknown_version`, `truncated`, `n_too_large`, `hash_collision`} | Frames descartados antes de publicar. |
| `lora_cache_hits_total` | counter | `kind` ∈ {`device`, `sensor`} | Resoluciones servidas desde cache local. |
| `lora_cache_misses_total` | counter | `kind` ∈ {`device`, `sensor`} | Fueron al backend. |
| `lora_outbox_size` | gauge | — | Tamaño actual de la cola pendiente. |
| `lora_outbox_dropped_total` | counter | `qos` ∈ {`0`, `1`} | Drops por FIFO al llenarse. |
| `lora_publish_errors_total` | counter | — | Fallos al publicar al broker (excluyendo backpressure). |
| `lora_backpressure_drop_total` | counter | — | Frames descartados por outbox > 1 000. |
| `lora_link_rssi_dbm` | gauge | — | Última lectura de RSSI del DX-LR02. |
| `lora_link_snr_db` | gauge | — | Última lectura de SNR. |
| `lora_uart_errors_total` | counter | — | Errores transitorios de UART. |
| `lora_uart_overflow_total` | counter | — | Veces que el buffer UART desbordó. |
| `lora_frame_queue_overflow_total` | counter | — | Veces que `frame_queue` estuvo lleno. |
| `lora_backend_unreachable_total` | counter | — | Lookups al backend que fallaron. |

Registro: el bridge importa el `registry` global del firmware (no
crea uno propio). Esto es consistente con el patrón del resto de
loops (heartbeat, system sensors).

---

## 11. Endpoints del backend que necesita el bridge

El bridge consume los siguientes endpoints. Sólo el último puede no
existir hoy y se documenta como TODO con alternativa.

### 11.1 `POST /v1/auth/login` (existente)

Para obtener el JWT del gateway si el bridge necesita hablar con
endpoints autenticados HTTP del backend (los lookups de cache).
Alternativa: si el JWT del firmware principal ya está disponible en
memoria (el firmware se autentica al boot vía
`POST /v1/devices/{id}/auth-token` o equivalente), reusarlo. **No
inventar un flujo de auth nuevo.**

### 11.2 `GET /v1/devices?transport=lora&org_id=...` (existente — verificar query)

Lista devices LoRa de la org. Usado en el refill al boot. **Verificar**
que el query param `transport=lora` ya filtra correctamente (depende
de si la migración 0002 añadió la columna `transport` con
`CheckConstraint("transport IN ('wifi','lora','ethernet','ble')")` —
ver [`hardware-spec.md §7.1`](./hardware-spec.md#71-migración-0002--extender-devices)).

Respuesta esperada (extracto):

```json
{
  "items": [
    {
      "id":         "0190b2c5...",
      "serial":     "xiao-PE-0001",
      "type":       "mcu",
      "role":       "sensors",
      "transport":  "lora",
      "field_id":   "...",
      "zone_id":    "...",
      "sensors": [
        { "id": "...", "sensor_type": "air_temperature", "unit": "°C" },
        { "id": "...", "sensor_type": "humidity",        "unit": "%RH" },
        { "id": "...", "sensor_type": "pressure",        "unit": "hPa" }
      ]
    },
    ...
  ]
}
```

El bridge calcula los hashes localmente:
`device_serial_hash = sha256(serial)[:8]` y para cada sensor
`sensor_id_hash = sha256(sensor_uuid.bytes)[:4]` (LE).

### 11.3 `GET /v1/devices?serial_hash=<hex>` — **probablemente NO existe**

Lookup individual por `device_serial_hash`. **Verificar** y, si no
existe, ofrecer dos caminos:

**Camino A — añadir endpoint al backend (TODO):**

```
GET /v1/devices?serial_hash=b2c5e0c54d2f8a3b
→ devuelve el device cuyo SHA-256(serial)[:8] == el hex provisto
```

Requiere un índice funcional en `devices` o cálculo on-the-fly (lento
si hay 10K devices). Implementación recomendada: añadir columna
generada `devices.serial_hash` (calculada por trigger o por la app al
INSERT/UPDATE) con índice B-tree.

**Camino B — alternativa sin tocar el backend:**

El bridge mantiene **un mapeo completo en cache** (todas las filas
LoRa de la org, recargado cada 1 h). Resolución sin lookups bajo
demanda. Menos eficiente en RAM (suma ~200 B por device → 200 KB para
1 000 nodos: aceptable) pero no requiere cambios en el backend.

**Recomendación para V1:** **camino B** — adoptar el refill total
horario como contrato y no añadir el endpoint hasta que sea necesario.
Si el ritmo de claims es alto y un nodo recién registrado tiene que
esperar hasta 1 h para ser reconocido, mover a camino A.

### 11.4 `POST /v1/media/assets` (no usado por el bridge)

El bridge **no** sube imágenes — eso es responsabilidad exclusiva del
`vision_agent` (ver [`vision-agent-design.md`](./vision-agent-design.md)).
Se menciona aquí sólo para dejar claro el límite.

---

## 12. Decisiones a validar con hardware real

Formato consistente con
[`firmware-pi5-design.md §13`](./firmware-pi5-design.md#13-decisiones-a-validar-con-hardware-real):
qué se asume, cómo se valida, qué hacer si falla.

### 12.1 Alcance real del enlace LoRa con SF9/BW125

- **Asunción.** ~5 km línea de vista con antena dipolo estándar y
  TX=14 dBm; ~1–2 km en plantíos densos
  ([`hardware-spec.md §3.5`](./hardware-spec.md#35-dx-lr02--lora-asr6601-868915-mhz)).
- **Cómo se valida.** Caminar con un nodo XIAO+DX-LR02 alimentado por
  batería a 100, 250, 500, 1 000, 2 000, 5 000 metros de la Pi
  gateway, en línea de vista y en plantío con vegetación. Cada
  parada: 30 transmisiones espaciadas 10 s; medir frame-error-rate
  (`lora_frames_dropped_total{reason="crc"}` + frames no recibidos /
  transmitidos).
- **Si falla** (FER > 10 % a 2 km en plantío denso): subir TX a 22 dBm
  (con validación térmica §12.6); subir CR a 4/8 (más redundancia,
  menos throughput); planificar gateways adicionales por finca; en
  último caso migrar a SF10 o SF11 (más airtime, menos paquetes/h).

### 12.2 Throughput sostenible con N nodos publicando cada 5 min

- **Asunción.** Una Pi gateway puede manejar al menos 50 nodos LoRa
  con BME280 publicando cada 5 min sin saturar duty-cycle. Cálculo:
  50 nodos × 1 trama/5min × 165 ms airtime SF9 = 1.65 s de aire por
  minuto = 2.75 % duty-cycle (cómodo bajo el 10 % FCC en 915 MHz, no
  bajo el 1 % EU868).
- **Cómo se valida.** Simular tráfico con 5 nodos físicos + 45 nodos
  simulados (un Pi adicional con script que genera tramas LoRa
  válidas a intervalo). Medir `lora_outbox_size` (no debe crecer
  monotónicamente) y latencia bridge.
- **Si falla en EU868** (duty-cycle del gateway > 1 % al recibir
  reportes de los nodos): por design el gateway sólo recibe, no
  transmite — el límite no aplica al RX. Si el problema es CPU del
  Pi: profilar `process_frames` y mover `cache.lookup` a thread pool.

### 12.3 Latencia bridge (publicar al MQTT)

- **Asunción.** Latencia mediana < 1 s desde fin de recepción UART
  hasta `publish` confirmado al broker (con MQTT y backend OK). p99
  < 3 s.
- **Cómo se valida.** Instrumentar el bridge con métrica histograma
  `lora_bridge_latency_seconds` (recv_at → published_at). Generar
  carga sintética con 10 nodos a 1 paquete/s durante 30 min; revisar
  buckets `p50`, `p95`, `p99`.
- **Si falla** (p95 > 2 s): probablemente el cache miss + lookup
  síncrono al backend bloquea; cambiar lookup a fire-and-forget con
  fallback "drop + cache_miss" — la trama se pierde pero la siguiente
  ya tendrá hit en cache. Alternativa: precachear todos los devices
  al boot (camino B de §11.3).

### 12.4 Comportamiento del pin AUX del DX-LR02

- **Asunción.** AUX se levanta a HIGH cuando el módulo está listo
  para aceptar bytes UART; baja a LOW mientras transmite/recibe
  radio. La documentación oficial es escueta al respecto y mezcla
  comportamiento entre revisiones del firmware del ASR6601.
- **Cómo se valida.** Con un osciloscopio o logic analyzer en GPIO25:
  enviar un comando AT, observar el flanco. Enviar 10 frames LoRa
  largos consecutivos, observar el patrón.
- **Si falla** (AUX no se comporta como dice la doc): el bridge no
  depende **estrictamente** de AUX (es opcional para backpressure);
  si AUX es ruidoso o invertido, deshabilitar su lectura con
  `AGROFLOW_LORA_AUX_ENABLED=false`. Loguear timeouts ocasionales
  como `info` en vez de `warning`.

### 12.5 Estabilidad del UART a 115200 baud con paquetes largos

- **Asunción.** El UART de la Pi 5 (PL011) sostiene 115200 8N1 con
  tramas de 16 tuplas (139 B) sin caracteres perdidos.
- **Cómo se valida.** Enviar 1 000 tramas con `n=16` consecutivas
  desde un emisor de prueba; contar CRC OK / total. Aceptable: ≥
  99.5 %.
- **Si falla** (CRC mismatch > 0.5 %): bajar baud a 57600 (suficiente
  para SF9, el cuello de botella es el aire); revisar tierra común;
  acortar el cableado UART (< 30 cm); o añadir resistencias pull-up
  10 kΩ en TX/RX.

### 12.6 Comportamiento térmico del DX-LR02 a 22 dBm sostenido

- **Asunción.** El módulo no requiere disipador para uso RX sostenido
  + TX ocasional (gateway). A 22 dBm TX sostenido podría
  thermal-throttle si la caja IP67 atrapa calor.
- **Cómo se valida.** Termopar pegado al SoC ASR6601; medir
  temperatura tras 1 h de operación normal y tras 5 min de TX al 50 %
  duty-cycle a 22 dBm. Umbral preocupante: > 85 °C según datasheet
  típico del ASR6601.
- **Si falla** (> 85 °C en operación normal): pegar pequeño
  disipador 10×10×5 mm; bajar TX a 17 dBm; mejorar ventilación de la
  caja IP67 con grommet ventilado.

### 12.7 Comportamiento de `outbox` en WAN intermitente real

- **Asunción.** La cola SQLite drena en < 60 s tras restablecer
  conexión, con flota mediana (~50 nodos × 8 horas sin conexión = ~2
  400 mensajes pendientes).
- **Cómo se valida.** Cortar la conexión WAN del Pi durante 8 h con
  tráfico normal; restablecer; medir tiempo hasta `outbox.size() == 0`
  y verificar orden temporal de los inserts en `telemetry_readings`.
- **Si falla** (drenado > 5 min o orden roto): reducir batch size de
  100 → 25 (más conservador con timeouts); revisar throttling del
  broker (Mosquitto puede tener `max_inflight_messages`).

### 12.8 Persistencia y resiliencia del cache SQLite ante power-loss

- **Asunción.** SQLite con journaling WAL sobrevive a cortes
  abruptos de corriente (Pi desconectada sin shutdown).
- **Cómo se valida.** Desconectar abruptamente la Pi 50 veces durante
  operación con cache en uso; al reboot verificar integridad
  (`PRAGMA integrity_check`).
- **Si falla** (`SQLITE_CORRUPT` recurrente): activar PRAGMA
  `journal_mode=WAL` y `synchronous=NORMAL` explícitos; documentar
  protección con UPS pequeño (BatteryHat) en el runbook.

---

## 13. Riesgos y trabajo futuro

### 13.1 Cifrado de payloads LoRa

V1 envía **en claro** (consistente con
[`hardware-spec.md §8`](./hardware-spec.md#8-seguridad-y-multi-tenancy)).
Riesgo aceptado: los datos ambientales (T, HR, P) son de baja
sensibilidad. Trabajo futuro: AES-128-GCM con **clave pre-compartida
por organización** (no por dispositivo, para no manejar PKI en el
ESP32-C3). La clave se distribuye en el claim y vive en flash del
nodo. Estructura: añadir un byte `cipher` al frame entre `ver` y
`type`, e IV de 12 B antes de `device_serial`. Versionar como
`ver=0x02`.

### 13.2 Comandos hacia nodos LoRa

No soportados en V1 ni V2 inicial. Ver
[`hardware-spec.md §6.4`](./hardware-spec.md#64-comandos-hacia-el-campo)
para el diseño futuro: ventana RX corta tras cada TX del nodo
(Class A LoRaWAN-like), TTL del comando en el backend (60 min
configurable), estado `expired` reflejado en la app.

### 13.3 Múltiples gateways en una misma finca

Posible (reduce dead zones). Requiere **deduplicación de paquetes en
backend**: el mismo frame puede llegar a 2 gateways y duplicarse en
`telemetry_readings`. Mitigación futura: clave de deduplicación
`(device_serial_hash, ts, n, first_value_hash)` con TTL en Redis del
backend; las publicaciones del bridge llevan un campo extra
`gw_id` que se ignora pero permite trazabilidad.

### 13.4 Migración a LoRaWAN con ChirpStack

Si el producto necesita roaming entre fincas o servidor de red
estándar, migrar al stack LoRaWAN. ChirpStack puede correr en la
misma Pi gateway. El `lora_bridge` se reemplaza por un network server
completo; los nodos requieren firmware compatible con OTAA/ABP. Es un
cambio grande pero las interfaces hacia el backend (mismos tópicos
MQTT) se mantienen.

### 13.5 OTA de firmware para nodos LoRa

Fuera del scope V1/V2. Reservar tópicos similares a los del Pi
(`agroflow/<orgId>/<deviceId>/ota/manifest` y `.../ota/status`,
[`hardware-spec.md §9`](./hardware-spec.md#9-operación-observabilidad-y-mantenimiento)).
El bridge actuaría como puente bidireccional para esos mensajes, con
las mismas restricciones de duty-cycle.

### 13.6 Telemetría avanzada del DX-LR02

Hoy se publican `rssi`, `snr`, `lora_link` y `lora_duty_cycle`
([`data-model-spec.md §7.4`](./data-model-spec.md#74-dx-lr02-lora-asr6601--telemetría-de-radio)).
Trabajo futuro: histogramas de RSSI por nodo (para detectar
degradación lenta de un nodo específico), métrica de "nodos
silenciosos" (cuántos serials esperados no se han visto en N horas)
exportada al backend para alerting.

---

> **Final.** Cuando V2 se aborde, el flujo es: leer este documento,
> verificar las 8 decisiones de §12 con el hardware real, refinar
> umbrales en caso necesario, traducir el pseudocódigo de §7 a Python
> (~600–900 LoC estimadas), reemplazar el cuerpo del stub
> [`firmware-pi5-design.md §11.2`](./firmware-pi5-design.md#112-lora_bridgepy-stub-v1)
> y mantener verde el test `tests/test_stubs.py` actualizándolo a
> tests de comportamiento real.
