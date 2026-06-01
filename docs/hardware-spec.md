# AgroFlow AI — Especificación de Hardware y Plan de Integración con el Backend

> Documento normativo. Define **qué hardware** compone la planta física de
> AgroFlow AI y **cómo** debe adaptarse el backend
> (`src/agroflow/...`, broker MQTT, base de datos TimescaleDB) para que cada
> dispositivo encaje en el contrato del sistema descrito en
> [`backend-blueprint.md`](./backend-blueprint.md).
>
> **Lecturas complementarias obligatorias**:
> - [`docs/data-model-spec.md`](./data-model-spec.md) — modelo de datos,
>   identidad multi-tenant, catálogos.
> - [`docs/frontend-alignment.md`](./frontend-alignment.md) — set canónico
>   de nombres (`sensor_type`, `Device.role`, severidades). Cuando hay
>   conflicto entre esos documentos y este, **prevalece
>   `frontend-alignment.md`** para nombres y `data-model-spec.md` para
>   esquemas de DB.
>
> Su lectura es obligatoria antes de:
> - registrar un nuevo modelo de dispositivo,
> - escribir firmware en la capa edge,
> - tocar el módulo `devices`, el suscriptor MQTT, o las ACLs de Mosquitto.

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Inventario de componentes](#2-inventario-de-componentes)
3. [Análisis técnico por componente](#3-análisis-técnico-por-componente)
   1. [Seeed Studio XIAO ESP32-C3](#31-seeed-studio-xiao-esp32-c3)
   2. [Sensor ambiental BME280](#32-módulo-sensor-ambiental-bme280)
   3. [Raspberry Pi 5](#33-raspberry-pi-5)
   4. [Raspberry Pi AI Camera (Sony IMX500)](#34-raspberry-pi-ai-camera-sony-imx500)
   5. [DX-LR02 — LoRa ASR6601, 868/915 MHz](#35-dx-lr02--lora-asr6601-868915-mhz)
4. [Arquitectura de referencia](#4-arquitectura-de-referencia)
5. [Roles y mapeo al modelo `devices` del backend](#5-roles-y-mapeo-al-modelo-devices-del-backend)
6. [Contratos de datos por dispositivo](#6-contratos-de-datos-por-dispositivo)
7. [Cambios necesarios en el backend](#7-cambios-necesarios-en-el-backend)
8. [Seguridad y multi-tenancy](#8-seguridad-y-multi-tenancy)
9. [Operación, observabilidad y mantenimiento](#9-operación-observabilidad-y-mantenimiento)
10. [Plan de implementación incremental](#10-plan-de-implementación-incremental)
11. [Riesgos, supuestos y trabajo futuro](#11-riesgos-supuestos-y-trabajo-futuro)

---

## 1. Resumen ejecutivo

AgroFlow AI tiene tres capas de cómputo bien diferenciadas que conviven
en una misma finca:

- **Nodo sensor (edge)**: un *XIAO ESP32-C3* con un *BME280*. Mide
  temperatura, humedad relativa y presión barométrica con consumo
  ultra-bajo para operar con batería en el campo durante meses.
- **Nodo gateway / borde computacional**: una *Raspberry Pi 5* con la
  *Raspberry Pi AI Camera* (Sony IMX500) y un *DX-LR02* enchufado por
  UART. La Pi 5 concentra LoRa, ejecuta inferencia de visión en el
  propio sensor IMX500, publica al broker MQTT y orquesta actuadores.
- **Servidor / nube (este repo)**: Mosquitto + FastAPI + TimescaleDB.
  Persiste telemetría, evalúa reglas, envía comandos de riego, expone
  HTTP/REST a la app y al frontend.

Hay **dos caminos físicos** posibles para los nodos sensor:

| Camino | Cuándo se usa | Tecnología radio |
|---|---|---|
| **Wi-Fi directo** | Nodos cerca de un AP / dentro de una nave. | Wi-Fi 2.4 GHz del ESP32-C3 → MQTT directo al broker. |
| **LoRa multi-hop** | Nodos en campo abierto, sin Wi-Fi, sin red eléctrica. | LoRa 868/915 MHz al gateway (Pi 5 + DX-LR02), que reempaqueta a MQTT. |

El backend ya soporta los tipos de dispositivo necesarios
(`pi`, `mcu`, `camera`, `gateway`) en la enum `DEVICE_TYPES` del modelo
[`Device`](../src/agroflow/modules/devices/models.py), así que esta
integración no requiere romper el esquema actual de la base de datos;
sí requiere extender el módulo `devices` con sub-tipos, ampliar el
suscriptor MQTT y añadir un **proceso bridge LoRa↔MQTT** que corre en
la Pi 5.

---

## 2. Inventario de componentes

| # | Componente | Categoría funcional | Rol en AgroFlow | Tipo `Device` |
|---|---|---|---|---|
| 1 | Seeed Studio XIAO ESP32-C3 | MCU IoT (Wi-Fi + BLE) | Adquisición de datos del BME280 y publicación MQTT / envío LoRa. | `mcu` |
| 2 | Sensor ambiental BME280 | Sensor digital ambiental (T / HR / P) | Fuente de tres lecturas físicas (modelados como tres `Sensor` lógicos). | — (no es un Device, es Sensor) |
| 3 | Raspberry Pi 5 | SBC (computadora de placa única) | Nodo de borde / gateway. Ejecuta el bridge LoRa↔MQTT, hosts opcionales del broker en sitios desconectados, ejecuta el cliente de cámara. | `pi` / `gateway` |
| 4 | Raspberry Pi AI Camera (IMX500) | Cámara con NPU integrado | Visión por computadora en el sensor: detección de objetos / plagas / estados de cultivo. Emite eventos de inferencia, no streams crudos. | `camera` |
| 5 | DX-LR02 (ASR6601, 868/915 MHz) | Transceptor LoRa UART de largo alcance | Enlace radio entre nodos sensor y gateway cuando no hay Wi-Fi. | (módulo dentro de un `mcu` o un `gateway`) |

> El BME280 y el DX-LR02 **no son `Device`** desde el punto de vista del
> backend: son periféricos atornillados a un `Device`. El BME280 se
> modela como **tres `Sensor` lógicos** colgando del XIAO; el DX-LR02 es
> un transporte y no aparece como tal en la base de datos (sí en
> `Device.firmware` y opcionalmente en un campo de metadata).

---

## 3. Análisis técnico por componente

### 3.1 Seeed Studio XIAO ESP32-C3

**Qué es.** Placa de desarrollo extremadamente compacta (~21 × 17.5 mm)
construida alrededor del SoC ESP32-C3 de Espressif. CPU RISC-V de 32 bits
hasta 160 MHz, 400 KB de SRAM, 4 MB de flash externa, USB-C nativo,
conector u.FL para antena externa, y carga de batería LiPo integrada.

**Conectividad.**

- Wi-Fi 2.4 GHz IEEE 802.11 b/g/n.
- Bluetooth 5.0 Low Energy.
- Soporta el protocolo **ESP-NOW** (mesh ligero entre ESP32 sin AP).

**Interfaces para sensores.**

- 11 GPIO digitales (todos PWM-capaces).
- 4 entradas analógicas (ADC SAR de 12 bits, hasta 6 canales).
- 1× I²C (pines por defecto **D2 (SDA)** / **D3 (SCL)**) — el camino que
  usamos para el BME280.
- 3× SPI, 2× UART (para hablar con el DX-LR02 cuando el XIAO actúa
  como nodo sensor con backhaul LoRa).
- USB-Serial/JTAG full-speed para flasheo y debug.

**Consumo.** Es el dato crítico para nodos a batería:

| Modo | Corriente típica | Comentario |
|---|---|---|
| Activo, Wi-Fi TX/RX | ~75 mA | Sólo durante el envío de la lectura. |
| Modem-sleep, BLE on | ~27 mA | Útil para alarmas / configuración. |
| **Deep-sleep** | **~44 µA** | Estado nominal entre muestras. |

Con muestreo cada 5 min y *deep-sleep* el resto del tiempo, una batería
LiPo de 2500 mAh dura **>1 año** (los tests publicados por Seeed
reportan ~139 mAh / mes).

**Implicaciones para el backend.**

- Como el nodo está dormido casi siempre, el backend **no puede esperar
  respuesta inmediata** a un comando. Esto encaja con el patrón actual
  `commands: queued → dispatched → ack | failed | expired` (modelo
  [`Command`](../src/agroflow/modules/irrigation/models.py)). El estado
  `expired` adquiere especial importancia para nodos LoRa.
- Cada lectura debe llevar `ts` generado en el ESP32-C3 (epoch UTC) —
  pero el reloj del MCU es **impreciso entre arranques**: sólo es
  fiable si hubo un *sync* NTP previo o si el `ts` se inyecta en el
  gateway. El backend usa `ts` para orden lógico y `received_at` para
  auditoría, así que la divergencia de relojes está cubierta.

**Limitaciones a registrar.**

- Sólo Wi-Fi 2.4 GHz; no funciona en redes que sólo emiten 5 GHz.
- Strapping pins GPIO2, GPIO8, GPIO9 condicionan el modo de arranque:
  no se pueden usar para circuitos que los mantengan en estado
  arbitrario al boot.

---

### 3.2 Módulo sensor ambiental BME280

**Qué es.** Sensor digital Bosch que combina en un mismo encapsulado
medidas de temperatura, humedad relativa y presión barométrica.
Estandar de facto en estaciones meteorológicas DIY y nodos IoT
agrícolas por su buen balance precisión / coste / consumo.

**Rangos y exactitud.**

| Magnitud | Rango operativo | Exactitud típica |
|---|---|---|
| Temperatura | −40 °C a +85 °C | ±1.0 °C (0–65 °C); ±1.5 °C fuera. |
| Humedad relativa | 0 % a 100 % | ±3 % HR. |
| Presión absoluta | 300 hPa a 1100 hPa | ±1 hPa (0–65 °C). |

Con la presión calibrada se puede estimar altitud relativa con
~±1 m de exactitud, útil para detectar cambios atmosféricos rápidos
asociados a tormentas.

**Interfaces.**

- I²C: direcciones **0x76** (default) o **0x77** (vía jumper) —
  permite dos sensores en el mismo bus.
- SPI 3-wire o 4-wire.

**Cableado canónico con el XIAO ESP32-C3.**

| BME280 | XIAO ESP32-C3 | Notas |
|---|---|---|
| VCC | 3V3 | Tolerante a 3.3 V; algunos módulos breakout llevan LDO a bordo. |
| GND | GND | |
| SDA | D2 | I²C SDA por defecto. |
| SCL | D3 | I²C SCL por defecto. |
| CSB / SDO | NC | Sólo si se usa SPI o se cambia la dirección I²C. |

**Modelado en el backend.**

Un único BME280 se materializa como **tres filas en `sensors`** colgando
del mismo `device_id` (el XIAO). Los `sensor_type` son los códigos
canónicos del catálogo `sensor_types` (ver
[`data-model-spec.md §5`](./data-model-spec.md#5-catálogo-de-tipos-de-sensor-sensor_types)
y [`frontend-alignment.md §3`](./frontend-alignment.md#3-catálogo-canónico-de-sensor_types)):

```text
sensor_type='air_temperature'  unit='°C'  name='BME280 T'
sensor_type='humidity'         unit='%RH' name='BME280 HR'  (humedad de aire)
sensor_type='pressure'         unit='hPa' name='BME280 P'
```

> Nota: `humidity` (sin prefijo) significa **humedad del aire** en todo
> el sistema. La humedad de suelo se llama `soil_moisture`. Esta es la
> convención del frontend (`SensorMetric`) y la respetan los tres
> documentos.

Cada lectura va a `telemetry_readings` con su `sensor_id` propio y
`value_num`. El JSON publicado por el XIAO en MQTT envía las tres
magnitudes en un mismo mensaje *batch* para minimizar tiempos de
Wi-Fi (ver §6.1).

**Calibración.** El campo `sensors.calibration_json` se usa para guardar
*offsets* finos por sensor físico (típicamente medibles solo cuando hay
referencia en campo) — p.ej. `{"t_offset": -0.4, "h_offset": +2.1}`.
El backend aplica el offset al leer o al exportar, pero **conserva el
valor crudo** en `telemetry_readings` para no falsificar el histórico.

---

### 3.3 Raspberry Pi 5

**Qué es.** Computadora de placa única (SBC) basada en el SoC Broadcom
BCM2712 (Cortex-A76 quad-core a 2.4 GHz). Variantes de 2/4/8/16 GB de
RAM LPDDR4X. Disponible un controlador I/O propio (RP1) que mueve USB,
Ethernet y GPIO.

**Periféricos relevantes.**

- 2× USB 3.0 + 2× USB 2.0.
- Gigabit Ethernet con throughput dedicado.
- PCIe 2.0 (1 carril) por FFC — entrada para NVMe o aceleradores
  externos en futuras revisiones.
- 2× conectores CSI/DSI MIPI de 4 carriles cada uno — el camino físico
  para la AI Camera.
- 40-pin GPIO header compatible con HATs previos.
- RTC con respaldo opcional por batería; botón de power.

**Energía.**

- Alimentación recomendada 5 V / 5 A (USB-C). Con cargadores 5 V / 3 A
  el firmware *limita* el corriente disponible por USB, lo que en
  AgroFlow se traduce en: si conectas la AI Camera + un módulo LoRa
  externo + un disco USB, **usa la PSU oficial de 27 W** para evitar
  *brown-outs*.
- Idle: ~2.7 – 3.5 W según variante. Bajo carga sostenida con cámara
  haciendo inferencia puede subir a ~8 – 10 W.

**Rol en AgroFlow.**

La Pi 5 es la pieza más versátil del set y puede operar en **dos modos
distintos** según la topología del despliegue:

- **Gateway de borde (modo `gateway`).** Recibe paquetes LoRa del
  DX-LR02 (UART), los des-empaqueta y los re-publica al broker
  Mosquitto del servidor central por TCP/MQTT. No persiste datos a
  largo plazo. Opcionalmente sincroniza un buffer SQLite local cuando
  pierde Internet (*store-and-forward*).
- **Nodo principal con cámara (modo `pi`).** Hosting de la AI Camera,
  ejecutor del pipeline de inferencia (`rpicam-apps` o `picamera2` con
  el modelo IMX500), y publicador de **eventos de inferencia**
  (no de los frames crudos) al broker. La Pi 5 también puede ejecutar
  Mosquitto local si el despliegue es **standalone en finca** sin
  conexión permanente al servidor central.

**Implicaciones para el backend.**

- El backend distingue `pi` y `gateway` por la columna `Device.type` y
  esto **ya está soportado** (`DEVICE_TYPES = ("pi", "mcu", "camera",
  "gateway")`). Para diferenciar finamente (Pi 5 vs gateway-puro)
  usamos `Device.firmware` con un naming estable
  (`agroflow-gateway/1.2.3` vs `agroflow-edge/1.2.3`).
- El servidor central debe aceptar conexiones MQTT entrantes desde la
  Pi sobre el mismo puerto 1883/8883 y aplicar ACL: la Pi escribe
  *por delegación* tópicos de varios sensores que cuelgan de ella
  (todos los del LoRa). Hay que ampliar la ACL plantilla actual.

---

### 3.4 Raspberry Pi AI Camera (Sony IMX500)

**Qué es.** Cámara de 12 MP con sensor *Sony IMX500* que integra en el
mismo encapsulado un **acelerador de redes neuronales** y un Image
Signal Processor (ISP) reducido. La novedad arquitectónica es que el
modelo de IA corre **dentro del sensor**: la Pi sólo recibe los
*tensores de salida* (bounding boxes, clases, confianzas), no los
píxeles.

**Lo que la hace especial.**

- Latencia muy baja y CPU de la Pi 5 libre durante la inferencia.
- Modelos pre-compilados a formato `.rpk` específico del IMX500.
- Soporte oficial en `rpicam-apps` y `picamera2` (Python).
- Ejemplo de referencia: **MobileNet-SSD** detecta objetos a **~30 FPS
  @ 1920×1080** sin que la Pi haga post-procesado.
- Lleva un RP2040 a bordo como front-end MIPI.

**Modelos típicos que carga el equipo AgroFlow.**

- MobileNet-SSD para detección de animales / personas / vehículos en el
  predio (vigilancia de campo).
- Modelos customizados (entrenados aparte) para detección de plagas o
  estados fenológicos de cultivo. El IMX500 acepta cualquier modelo
  empaquetado por la herramienta de Sony AITRIOS.

**Lo que NO debe ir al backend.**

- **Frames crudos** ni vídeo continuo. El ancho de banda y la
  privacidad lo desaconsejan; además violaría el espíritu de la
  arquitectura, donde la Pi es *edge*.
- *Tensors* brutos. La Pi 5 los traduce a una *estructura de evento*
  legible (clase, confianza, bbox) antes de publicarlos.

**Lo que sí puede ir al backend.**

- Un **evento de inferencia** por cada detección o por cada *ventana*
  configurable (p.ej. resumido cada 5 s).
- Opcionalmente, una **imagen recortada** del bounding box, guardada
  como `MediaAsset` (el modelo ya existe en
  `src/agroflow/modules/media/models.py`), para revisión humana.

**Modelado.** La cámara se registra como `Device` de tipo `camera`.
Cuelga de ella un `Sensor` lógico (`sensor_type='vision_event'`,
`unit='event'`) que recibe eventos en `value_json` con el detalle de la
detección. Esto permite re-utilizar el pipeline existente de
TimescaleDB sin introducir un módulo nuevo en v0.

---

### 3.5 DX-LR02 — LoRa ASR6601, 868/915 MHz

**Qué es.** Módulo LoRa basado en el SoC **ASR6601** (chip que integra
modem LoRa SX1262-like + MCU ARM Cortex-M0+). Se expone al exterior
como un **puente serie**: se le habla por UART con comandos AT y él
se encarga de todo el protocolo radio. Hay variantes 433/470 MHz y
**868/915 MHz** — usamos la 868/915 MHz por libertad regulatoria en
LATAM/EU.

**Parámetros radio.**

- Modulación LoRa con SF (spreading factor), BW (bandwidth) y CR
  (coding rate) configurables vía AT.
- Potencia hasta **22 dBm**.
- Sensibilidad declarada hasta **-138 dBm**.
- Alcance **típico ~5 km** en línea de vista (mucho menos con
  obstáculos; en plantíos densos contar con 1–2 km).
- Baudios UART soportados: 1200, 2400, 9600, 19200, 38400, 57600,
  115200, 128000.

**Pinout funcional.**

| Pin | Función |
|---|---|
| VCC | 3.3–5.5 V |
| GND | — |
| UART_TX / UART_RX | Datos. |
| M0, M1 | Modo de operación (transparente / AT / sleep). |
| AUX | Línea de *busy / packet ready*; útil para que el host sepa cuándo el módulo está libre. |

**Topología que adoptamos.**

```
  Nodo sensor LoRa             Gateway (Pi 5 + DX-LR02)
  ┌──────────────┐                ┌─────────────────────┐
  │ XIAO ESP32-C3│   LoRa radio   │ DX-LR02 ← UART → Pi5│
  │  + BME280    │ ─────────────► │  Bridge agent.py    │
  │  + DX-LR02   │                │   LoRa frame → MQTT │
  └──────────────┘                └─────────┬───────────┘
                                            │ MQTT 1883/8883
                                            ▼
                                     Mosquitto (server)
```

**Trama LoRa propietaria.**

Como LoRa puro (no LoRaWAN) **no tiene capa de aplicación**, definimos
una trama propia minimalista para que el gateway sepa de qué
`sensor_id` viene cada lectura y la traduzca al tópico MQTT correcto.
Se documenta en §6.3.

**Limitaciones a registrar.**

- **No es LoRaWAN.** No hay ADR, ni servidor de red, ni roaming entre
  gateways. Una sola Pi gateway = un solo punto de fallo radio en cada
  parcela. (Es aceptable en MVP; v1 puede migrar a LoRaWAN con
  ChirpStack si se requiere.)
- *Duty cycle* regulado en EU868 (≤1 %): el firmware debe respetar un
  intervalo mínimo entre envíos. En 915 MHz (Americas) hay reglas FCC
  por *dwell time* pero el limite efectivo es menos restrictivo.
- AT-mode añade latencia (~decenas de ms por comando). En modo
  *transparente* es más rápido pero menos seguro contra errores.

---

## 4. Arquitectura de referencia

```
┌────────────────────────────────── Finca ──────────────────────────────────┐
│                                                                            │
│   [Nodo sensor LoRa]            [Nodo sensor Wi-Fi]    [Nodo principal Pi] │
│   XIAO ESP32-C3                 XIAO ESP32-C3          Raspberry Pi 5      │
│   + BME280                      + BME280                + AI Camera        │
│   + DX-LR02 (UART)              Wi-Fi 2.4 GHz           + DX-LR02 (UART)   │
│   batería 18650                 alimentado a 5 V                            │
│        │                              │                       │            │
│        │ LoRa 868/915 MHz             │                       │            │
│        │                              │                       │            │
│        ▼                              │                       │            │
│   ┌────────────────────────────┐      │                       │            │
│   │ Gateway opcional / o la    │      │                       │            │
│   │ propia Pi 5 con DX-LR02    │◄─────┘                       │            │
│   │ ejecuta `lora_bridge`      │                               │            │
│   └────────┬───────────────────┘                              │            │
│            │  MQTT publish (Wi-Fi/Ethernet)                   │            │
│            └─────────────┬─────────────────────────────────────┘            │
│                          │                                                  │
└──────────────────────────┼──────────────────────────────────────────────────┘
                           │   MQTT 1883 (LAN) / 8883 TLS (WAN)
                           ▼
┌────────────────────── Servidor AgroFlow ──────────────────────┐
│  Mosquitto (broker)                                            │
│  └─ subscriber.py  →  telemetry_readings (hypertable)          │
│  FastAPI                                                       │
│  └─ /v1/devices/register, /v1/commands/irrigation/run, ...     │
│  TimescaleDB (PostgreSQL 16)                                   │
└────────────────────────────────────────────────────────────────┘
                           ▲
                           │ HTTP REST + WebSocket
                           │
                  App móvil / Frontend
```

**Decisiones de diseño que conviene fijar por escrito.**

1. **El broker MQTT vive en el servidor**, no en la Pi 5. La Pi 5 es
   *cliente* MQTT igual que cualquier ESP32. (Excepción: despliegues
   *standalone* sin conexión a Internet permanente — ahí la Pi corre
   un Mosquitto local y replica al servidor cuando recupera red.)
2. **LoRa es transporte, no entidad lógica.** Los sensores LoRa se
   modelan en la DB exactamente igual que los sensores Wi-Fi; el único
   que cambia es por dónde llegan los bytes al broker.
3. **La AI Camera no transporta píxeles por MQTT.** Emite eventos
   estructurados. Imágenes opcionales se suben por HTTP al endpoint
   `MediaAsset`.
4. **El backend ya no debe hacer suposiciones sobre Wi-Fi.** El
   `Device.firmware` y la metadata del registro deben llevar el medio
   de transporte para que el monitor de salud sepa qué esperar.

---

## 5. Roles y mapeo al modelo `devices` del backend

El modelo `Device` actual define:

```python
DEVICE_TYPES   = ("pi", "mcu", "camera", "gateway")
DEVICE_STATUSES = ("provisioned", "online", "offline", "disabled")
```

**Importante**: además de `type` (clase de hardware), el frontend
introduce `Device.role` (función operativa). Ambos coexisten —
ver [`frontend-alignment.md §6`](./frontend-alignment.md#6-devicetype-vs-devicerole):

```python
DEVICE_ROLES = ("camera", "sensors", "irrigation", "automation", "backup", "multipurpose")
```

Mapeo canónico:

| Pieza física | `Device.type` | `Device.role` | `Device.firmware` | Periféricos asociados |
|---|---|---|---|---|
| Nodo sensor solo Wi-Fi | `mcu` | `sensors` | `agroflow-xiao/1.x.x` | 3× `Sensor` (`air_temperature`, `humidity`, `pressure`) del BME280. |
| Nodo sensor LoRa | `mcu` | `sensors` | `agroflow-xiao-lora/1.x.x` | 3× `Sensor` ambientales; transporte LoRa declarado en metadata. |
| Nodo XIAO con relé/bomba | `mcu` | `irrigation` | `agroflow-xiao-relay/1.x.x` | 1× `Actuator` (relé) + sensores opcionales. |
| Raspberry Pi 5 con AI Camera | `pi` | `camera` | `agroflow-edge/1.x.x` | 1× `Sensor` `vision_event`; opcionalmente `Actuator`. |
| Raspberry Pi 5 multifunción | `pi` | `multipurpose` | `agroflow-edge/1.x.x` | Sensores `system` + posibles actuadores. |
| Raspberry Pi 5 puro gateway | `gateway` | `backup` o `multipurpose` | `agroflow-gateway/1.x.x` | Sin sensores propios; concentra los Sensor LoRa de los nodos. |
| Raspberry Pi AI Camera | (no es un Device autónomo) | — | — | Forma parte del Device `pi`. |
| DX-LR02 | (no es un Device autónomo) | — | — | Forma parte del Device `mcu` o `gateway` que lo aloja. |

**Mejora propuesta sobre el modelo actual.**

Hoy `Device` no tiene un campo libre de metadata. Para no crecer la
tabla con columnas, añadimos `meta_json: JSONB | None` (lo trataremos
como un patch suave en §7.1) donde se guardan:

```jsonc
{
  "transport": "wifi" | "lora" | "ethernet",
  "lora": { "freq_mhz": 915, "sf": 9, "bw_khz": 125 },
  "powered_by": "battery" | "mains" | "solar",
  "peripherals": ["bme280", "dx-lr02", "rpi-ai-camera"]
}
```

Esto es opcional pero hace la operación muy diagnosticable.

---

## 6. Contratos de datos por dispositivo

Esta sección extiende y especializa §9 del `backend-blueprint.md`
para los dispositivos reales de esta especificación. **Las reglas
generales del blueprint siguen vigentes**: jerarquía
`agroflow/<orgId>/<fieldId>/<zoneId>/...`, `ts` en epoch UTC,
QoS y `retain` según el blueprint.

### 6.1 XIAO ESP32-C3 + BME280 — Telemetría ambiental

**Tópico** (un mensaje por sensor lógico, igual que dicta el blueprint):

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading
```

**Payload mínimo** (tres mensajes por muestra: T, HR, P):

```json
{ "ts": 1715175600, "v": 23.4, "u": "°C",  "q": 0 }
{ "ts": 1715175600, "v": 62.1, "u": "%RH", "q": 0 }
{ "ts": 1715175600, "v": 1013, "u": "hPa", "q": 0 }
```

`q` es el `quality_flag` que ya entiende `TelemetryReading`. Valores
>0 reservados para fallos parciales (p.ej. `q=1` = lectura cerca del
límite, `q=2` = sensor recién despierto, calibrado dudoso).

**QoS:** 0, sin retain (alineado con el blueprint).

**Cadencia recomendada:** cada 5 minutos en producción. Configurable
desde firmware via un tópico de comandos (`agroflow/<org>/<dev>/config`,
extensión a contemplar en v1).

**Heartbeat:** una vez por hora a `agroflow/<orgId>/<deviceId>/heartbeat`
con el payload del blueprint (`uptime_s`, `fw`, `ip`). El backend lo usa
para actualizar `Device.last_seen_at` y disparar `status='offline'`
cuando se pierde N heartbeats consecutivos.

### 6.2 Raspberry Pi AI Camera — Evento de inferencia

**Tópico**:

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading
```

donde `<sensorId>` es el `Sensor` lógico `vision_event` de la Pi.

**Payload** (en `value_json` del backend):

```json
{
  "ts": 1715175600,
  "vj": {
    "model": "mobilenet-ssd-v2",
    "model_rev": "imx500-2024.10",
    "detections": [
      { "class": "person",  "score": 0.92, "bbox": [120, 200, 180, 340] },
      { "class": "vehicle", "score": 0.78, "bbox": [600, 220, 760, 380] }
    ],
    "frame_ms": 1715175600123,
    "img_ref": "media/2026/05/20/cam01-0001.jpg"
  },
  "q": 0
}
```

`img_ref` es opcional y apunta a un `MediaAsset` que la Pi sube por
HTTP. Si no hay subida (p.ej. evento de baja confianza), se omite.

**Cadencia.** Eventos *push* + un *digest* cada 60 s con un
resumen de detecciones de la ventana. El backend persiste todo en
`telemetry_readings` (`value_num=NULL`, `value_json=<vj>`).

**Detección de plagas / fenología** (modelos custom): mismo contrato.
Sólo cambia el contenido de `vj` (`crop_state: "stressed"`, etc.).

### 6.3 DX-LR02 — Trama LoRa entre nodo y gateway

LoRa por sí solo no transporta `JSON UTF-8 + 256 bytes` cómodamente
(el airtime sube rapidísimo). Definimos una **trama binaria compacta
versionada**.

**Estructura propuesta (v1, little-endian):**

| Offset | Tamaño | Campo | Comentario |
|---|---|---|---|
| 0 | 1 B | `ver` | `0x01` para la primera versión. |
| 1 | 1 B | `type` | `0x01` reading; `0x02` heartbeat; `0x03` alert. |
| 2 | 8 B | `device_serial` | Bytes 0–7 del SHA-256 del serial. |
| 10 | 4 B | `ts` | epoch seconds UTC. |
| 14 | 1 B | `n` | Nº de tuplas (sensor_id_hash, value). Para BME280 = 3. |
| 15 | `n×(4+4)` | `tuples` | Cada tupla: 4 B sensor_id_hash + 4 B float IEEE-754. |
| ... | 2 B | `crc16` | CRC-16/CCITT sobre [0..N-2]. |

**Compromiso:** cabe holgadamente en un payload LoRa con SF9/BW125
(unos ~120 B útiles) y mantiene la trazabilidad criptográfica del
dispositivo emisor. El gateway resuelve `device_serial` y
`sensor_id_hash` contra una tabla local (cache de los registros
hechos vía `POST /v1/devices/register`).

**Re-mapeo a MQTT** (responsabilidad del bridge en la Pi gateway):

1. Recibe la trama por UART.
2. Verifica CRC.
3. Resuelve `device_serial` → `(orgId, fieldId, zoneId, deviceId)`.
4. Resuelve cada `sensor_id_hash` → `sensorId` real.
5. Publica un mensaje MQTT por cada tupla en el tópico estándar
   `agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading` con el
   payload JSON del blueprint.
6. Republica heartbeat en `agroflow/<orgId>/<deviceId>/heartbeat`.

### 6.4 Comandos hacia el campo

Los actuadores cuelgan típicamente de la Pi 5 (modo `pi`) o de un
XIAO ESP32-C3 *con red eléctrica* y Wi-Fi (modo `mcu`). El contrato
del blueprint se respeta tal cual:

```
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/command   (QoS 1)
agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/state     (QoS 1, retain)
```

**Sobre comandos a actuadores en nodos LoRa**: dado el *duty cycle*
de EU868 y la latencia inherente, **no soportamos comandos en
tiempo real sobre LoRa en v0**. El nodo LoRa abre una ventana RX corta
después de cada TX (modo *Class A LoRaWAN-like* implementado en
firmware propio). Si no hay comando esperándolo cuando despierta, el
servidor marca el comando `expired` tras un TTL configurable
(por defecto 60 min). Documentar en el frontend.

---

## 7. Cambios necesarios en el backend

Este es el plan de obra concreto sobre el repo. **Nada de esto rompe
la migración actual `0001_initial_schema`** salvo el primer punto, que
es una migración aditiva.

### 7.1 Migración 0002 — extender `devices`

Aditiva. Añade dos columnas no-nullables-con-default:

- `devices.meta_json JSONB NULL` — descrito en §5.
- `devices.transport VARCHAR(16) NOT NULL DEFAULT 'wifi'` con
  `CheckConstraint("transport IN ('wifi','lora','ethernet','ble')")`.

Justificación: hacer queries del tipo "muéstrame todos los nodos LoRa
caídos hace >2 h" se vuelve trivial; sin esto, hay que parsear
`firmware` o `meta_json`.

Generación:

```powershell
alembic revision -m "add transport+meta_json to devices"
```

…y rellenar a mano `op.add_column(...)` (autogenerate va a hacer un
intento decente, pero hay que revisarlo y añadir el `CheckConstraint`).

### 7.2 Suscriptor MQTT — extender el ruteo de `vision_event`

`src/agroflow/modules/telemetry/subscriber.py` (a crearse según el
roadmap del README) debe contemplar:

- Distinguir mensajes con `v` numérico (camino actual) de mensajes
  con `vj` JSON (camino cámara). Si `vj` viene, persistir en
  `value_json`; si no, en `value_num`.
- No descartar mensajes con `value_num=NULL`: el `CheckConstraint`
  `value_present` ya cubre el invariante.

### 7.3 Bridge LoRa↔MQTT en la Pi (`infra/edge/lora_bridge/`)

Componente **fuera** del backend Python principal: vive en la Pi y se
distribuye como un paquete `pip` aparte o como contenedor. Esqueleto
de responsabilidades:

- Conectar al DX-LR02 por `/dev/ttyAMA0` (o el USB-Serial que toque),
  parser AT, lectura del buffer RX.
- Verificar CRC, traducir tramas a JSON, publicar a Mosquitto.
- Cache de mapeo `device_serial → (orgId, fieldId, zoneId, deviceId)`
  obtenido vía `GET /v1/devices?serial=...` al backend, con TTL de
  10 min.
- Modo *store-and-forward*: SQLite local con cola FIFO de mensajes no
  publicados; reintenta cuando MQTT se restablece.

**Repo sugerido:** monorrepo del backend, en `infra/edge/lora_bridge/`,
con su propio `pyproject.toml`. Empaquetado como systemd unit
(`agroflow-lora-bridge.service`).

### 7.4 Pipeline AI Camera (`infra/edge/vision_agent/`)

Otro componente edge. En Python sobre `picamera2` con `IMX500`:

- Carga modelo `.rpk` configurable.
- Por cada inferencia, agrupa detecciones por ventana de N segundos.
- Publica el evento a MQTT como `vision_event` (§6.2).
- Si confianza > umbral, sube imagen recortada por HTTP al endpoint
  `POST /v1/media/assets` (módulo `media`, ya modelado en
  `src/agroflow/modules/media/models.py`).

### 7.5 ACLs de Mosquitto — soportar gateway delegado

El blueprint propone ACLs por dispositivo con escritura limitada a
sus propios tópicos. Un **gateway LoRa** escribe en nombre de varios
dispositivos. La ACL del gateway debe permitir:

```
user gw_<gatewayId>
topic write agroflow/<orgId>/+/+/+/reading
topic write agroflow/<orgId>/+/heartbeat
topic write agroflow/<orgId>/+/log
topic readwrite agroflow/<orgId>/+/+/+/state
topic read agroflow/<orgId>/+/+/+/command
```

(es básicamente la ACL `dev_*` con el `<deviceId>` reemplazado por `+`
para los tópicos de heartbeat y log, porque el gateway publica en
nombre de otros).

La rotación de la pass del gateway debe hacerse igual que la de los
demás dispositivos (el blueprint §10 describe el flujo).

### 7.6 Endpoint `/v1/devices/register` — payload extendido

El endpoint que el README marca como "siguiente entrega" tendrá que
aceptar (Pydantic v2 model) los campos nuevos:

```jsonc
{
  "serial": "xiao-c3-0001",
  "type": "mcu",
  "transport": "lora",
  "firmware": "agroflow-xiao-lora/1.0.0",
  "meta": {
    "lora": { "freq_mhz": 915, "sf": 9, "bw_khz": 125 },
    "powered_by": "battery",
    "peripherals": ["bme280", "dx-lr02"]
  },
  "sensors": [
    { "sensor_type": "air_temperature", "unit": "°C"  },
    { "sensor_type": "humidity",    "unit": "%RH" },
    { "sensor_type": "pressure",    "unit": "hPa" }
  ]
}
```

El backend crea las filas (`Device` + 3× `Sensor`), genera credenciales
MQTT, inyecta la ACL en Mosquitto y devuelve `mqtt_username`,
`mqtt_password` (única vez en claro) y `device_id`.

### 7.7 Tests que hay que añadir

- Tests unitarios de parsing de trama LoRa (CRC, versiones futuras).
- Tests del subscriber: payload con `v` numérico vs `vj` JSON.
- Tests de integración con un Mosquitto efímero en `pytest-docker`
  para validar que un `INSERT` en `telemetry_readings` se produce
  por cada mensaje publicado en `.../reading`.
- Test de la migración 0002 (`alembic upgrade head` desde 0001).

---

## 8. Seguridad y multi-tenancy

- **Provisioning único por dispositivo.** Cada `Device` recibe usuario
  y password MQTT propios. Las passwords se hashean con bcrypt en el
  archivo `infra/mosquitto/passwords`. No se guardan en claro en la
  base de datos.
- **ACLs por dispositivo / por gateway.** Generadas al crear el
  `Device` y aplicadas con `kill -HUP` al broker. Recordatorio: el
  servidor central usa `allow_anonymous false`.
- **TLS en producción.** Mosquitto debe escuchar 8883 con certificado
  válido (Let's Encrypt). Los XIAO ESP32-C3 soportan TLS pero a costa
  de RAM y consumo; en LAN privada se puede mantener 1883 *no-TLS*
  con una VPN entre Pi y servidor.
- **Confidencialidad del enlace LoRa.** LoRa no cifra a nivel
  aplicación. La trama §6.3 puede llevar AES-128-GCM con clave
  pre-compartida por organización (no por dispositivo: a 256 KB de
  RAM total el ESP32-C3 no quiere manejar PKI). Esto **es trabajo
  futuro**; el MVP envía en claro confiando en el alcance corto y la
  baja sensibilidad del dato ambiental.
- **Imagenes y privacidad.** Las imágenes de la AI Camera pueden
  contener personas (trabajadores). Aplicar política de retención
  máxima de 30 días en `media_assets` y permitir borrado por
  organización (ya hay soft-delete en `organizations`).

---

## 9. Operación, observabilidad y mantenimiento

**Métricas Prometheus a añadir.**

- `mqtt_messages_received_total{topic_kind="reading|state|heartbeat|alert|log"}` (ya proyectado en el blueprint §19).
- `mqtt_messages_received_total{transport="wifi|lora"}` — nueva,
  permite ver caída de un gateway LoRa sin sospechar de Wi-Fi.
- `lora_frames_decoded_total`, `lora_frames_dropped_total{reason="crc|unknown_serial"}` — emitidas por el bridge LoRa.
- `vision_events_total{class}` — emitida por el `vision_agent`.

**Logs estructurados.**

- Todo módulo debe emitir JSON Lines (timestamp UTC, severity,
  module, device_id, correlation_id si aplica).
- El bridge LoRa debe loguear *cada* frame inválido (CRC, versión
  desconocida): es la única manera de detectar firmware mal compilado
  en el campo.

**Health-checks por dispositivo.**

El backend ya conoce `Device.last_seen_at`. Añadir un cron interno
(o un job APScheduler dentro del proceso FastAPI) que cada 5 min:

1. Marque `status='offline'` para devices con `last_seen_at <
   NOW() - INTERVAL '15 min'` y `status='online'`.
2. Genere un `Alert` de severidad `med` si pasan >2 h sin contacto.

Los umbrales pueden variar según `transport`: un nodo LoRa puede
publicar cada hora; un nodo Wi-Fi se asume conectado en todo momento.

**OTA (Over-The-Air updates).**

Fuera del alcance del MVP, pero conviene reservar tópicos:

```
agroflow/<orgId>/<deviceId>/ota/manifest   (server → device)
agroflow/<orgId>/<deviceId>/ota/status     (device → server)
```

Y un endpoint `/v1/devices/{id}/ota` que dispare la publicación.

---

## 10. Plan de implementación incremental

Encaja con el roadmap del `backend-blueprint.md §14` y el del
`README.md`. Cada hito es un PR pequeño y revisable.

| Hito | Entregable | Depende de |
|---|---|---|
| **H1** | Migración 0002 con `devices.transport` y `devices.meta_json`. | DB ya levantada (hecho). |
| **H2** | Endpoint `/v1/devices/register` aceptando el payload §7.6, generando credenciales MQTT y ACL por device. | Esqueleto FastAPI (siguiente entrega). |
| **H3** | `subscriber.py` con manejo de `value_num` *y* `value_json`. Tests con Mosquitto efímero. | H2. |
| **H4** | Firmware del nodo XIAO + BME280 sobre Wi-Fi publicando a MQTT (`PlatformIO` o Arduino IDE). Repositorio aparte o `firmware/xiao-wifi/`. | H3. |
| **H5** | Imagen del *vision agent* corriendo en la Pi 5 con la AI Camera (`picamera2` + IMX500). Publica `vision_event`. | H3. |
| **H6** | Firmware del nodo XIAO LoRa + `lora_bridge` corriendo en la Pi gateway. Trama §6.3 implementada. | H3, H5. |
| **H7** | Endpoint de comandos `/v1/commands/irrigation/run` con publicación MQTT QoS 1 y manejo de `ack`/`expired`. | H2. |
| **H8** | Reglas de riego sobre `Sensor` BME280 + `Actuator` (ej: regar 5 min si HR<35 % por 30 min). | H7. |
| **H9** | Health-checks de dispositivos + alertas de offline (§9). | H4–H6. |
| **H10** | OTA + cifrado opcional de trama LoRa. | Todos los anteriores. |

---

## 11. Riesgos, supuestos y trabajo futuro

**Supuestos vigentes.**

- En las parcelas hay al menos una Pi 5 con conexión a Internet
  (Wi-Fi LTE o Ethernet). Si no, el modelo *standalone* con
  Mosquitto en la Pi se activa.
- La regulación radio del país de despliegue permite **915 MHz** en
  América / **868 MHz** en Europa con potencia ≤22 dBm.
- Las pruebas iniciales son LAN; TLS se introduce antes de cualquier
  conexión por Internet pública.

**Riesgos técnicos.**

| Riesgo | Mitigación |
|---|---|
| Reloj del XIAO impreciso → `ts` corrido. | Sincronización SNTP al boot; si falla, el gateway sobreescribe `ts` con `received_at - 1s` y marca `q=2`. |
| Pérdida del enlace LoRa por interferencia. | Modo *store-and-forward* en el nodo emisor (buffer FIFO en flash). |
| Tópicos MQTT con UUIDs largos saturan el broker. | Ya elegimos UUIDs hex sin guiones; documentar y validar en `register`. |
| Brown-out de la Pi 5 cuando arrancan cámara + LoRa + USB. | Usar PSU oficial 27 W; documentar en runbook. |
| La AI Camera pone tensores en *value_json* que crecen mucho. | Limitar a las top-N detecciones por evento; *digest* cada 60 s para resumir. |
| Falta de cifrado en LoRa expone datos sensibles. | Datos ambientales son de bajo impacto; cifrado AES-GCM planificado en H10. |

**Trabajo futuro (post-MVP).**

- Migrar el enlace LoRa propietario a **LoRaWAN** con ChirpStack en
  la Pi, para soportar varios gateways y *roaming* entre parcelas.
- Añadir un acelerador AI externo por PCIe (Hailo-8L u otros) si los
  modelos no caben en el IMX500.
- Federar varios brokers Mosquitto entre fincas con MQTT bridge para
  jerarquías regionales.
- Soporte de comandos sobre LoRa con ventana RX1/RX2 al estilo
  LoRaWAN Class A (firmware dedicado).

---

## Anexo A — Cheat sheet de conexionado

**XIAO ESP32-C3 ↔ BME280 (I²C).**

```
XIAO  D2  (SDA) ───── BME280 SDA
XIAO  D3  (SCL) ───── BME280 SCL
XIAO  3V3       ───── BME280 VCC
XIAO  GND       ───── BME280 GND
```

**XIAO ESP32-C3 ↔ DX-LR02 (UART).**

```
XIAO  TX (D6)  ───── DX-LR02 RX
XIAO  RX (D7)  ───── DX-LR02 TX
XIAO  GND      ───── DX-LR02 GND
XIAO  3V3      ───── DX-LR02 VCC   (también admite 5 V)
XIAO  D8       ───── DX-LR02 M0   (selección de modo)
XIAO  D9       ───── DX-LR02 M1
XIAO  D10      ───── DX-LR02 AUX  (busy flag)
```

**Raspberry Pi 5 ↔ DX-LR02 (UART).**

```
Pi5  GPIO14 (TXD0) ── DX-LR02 RX
Pi5  GPIO15 (RXD0) ── DX-LR02 TX
Pi5  GND           ── DX-LR02 GND
Pi5  5V o 3V3      ── DX-LR02 VCC
Pi5  GPIO23/24/25  ── DX-LR02 M0 / M1 / AUX
```

**Raspberry Pi 5 ↔ AI Camera.**

Conector MIPI CSI dedicado (cable plano FFC de 22 pines, lado azul
hacia el conector USB). `sudo raspi-config` → `Interfaces` →
`Camera` → enable.

---

## Anexo B — Referencias

- Seeed Studio. *XIAO ESP32C3 Getting Started.* https://wiki.seeedstudio.com/XIAO_ESP32C3_Getting_Started/
- Seeed Studio. *XIAO ESP32C3 Power Consumption Tests.* https://files.seeedstudio.com/wiki/XIAO_WiFi/Resources/Seeed_Studio_XIAO_ESP32C3_Power_Consumption_Tests.pdf
- Bosch Sensortec. *BME280 Datasheet.* https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf
- Raspberry Pi Foundation. *Raspberry Pi 5 — product page.* https://www.raspberrypi.com/products/raspberry-pi-5/
- Raspberry Pi Foundation. *AI Camera documentation.* https://www.raspberrypi.com/documentation/accessories/ai-camera.html
- Sony Semiconductor Solutions. *Raspberry Pi AI Camera (IMX500).* https://www.aitrios.sony-semicon.com/edge-ai-devices/raspberry-pi-ai-camera
- DX-Smart. *DX-LR02 LoRa ASR6601 Module — User Manual.* https://manuals.plus/asin/B0DKXBNVDT
- HiveMQ. *LoRaWAN & MQTT integrations for IoT applications design.* https://www.hivemq.com/blog/lorawan-and-mqtt-integrations-for-iot-applications-design/
- `backend-blueprint.md` (este repo) — especificación canónica del backend.
