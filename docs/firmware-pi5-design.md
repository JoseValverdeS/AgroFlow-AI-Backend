# AgroFlow AI — Diseño del firmware para Raspberry Pi 5 (edge agent)

> Documento de diseño técnico exhaustivo del **firmware del Raspberry Pi 5**
> que correrá en cada nodo edge del sistema AgroFlow AI. Es el blueprint
> que la fase de implementación traducirá a Python real cuando llegue el
> hardware. **No contiene código ejecutable** — todo lo que parece código
> es pseudocódigo estructural (nombres de funciones, contratos y flujo).
>
> Fuentes canónicas que extiende este documento:
> [`backend-blueprint.md`](./backend-blueprint.md) §9 (contratos MQTT) y
> §19 (contrato edge ↔ backend); [`hardware-spec.md`](./hardware-spec.md)
> §3.3 (Pi 5), §3.4 (AI Camera IMX500), §3.5 (DX-LR02 LoRa), §4
> (arquitectura de referencia) y §6 (contratos por dispositivo);
> [`data-model-spec.md`](./data-model-spec.md) §7.2 (qué publica la Pi),
> §7.5 (heartbeats) y §7.6 (quality flags). En cualquier conflicto entre
> este documento y los anteriores **el backend manda** — el firmware se
> adapta, no al revés.

---

## Tabla de contenido

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Setup del sistema operativo](#2-setup-del-sistema-operativo)
3. [Stack Python y dependencias](#3-stack-python-y-dependencias)
4. [Arquitectura del firmware (visión)](#4-arquitectura-del-firmware-visión)
5. [Estructura de archivos del proyecto](#5-estructura-de-archivos-del-proyecto)
6. [Contratos MQTT que el firmware debe respetar](#6-contratos-mqtt-que-el-firmware-debe-respetar)
7. [Provisioning del firmware (cómo recibe sus credenciales)](#7-provisioning-del-firmware-cómo-recibe-sus-credenciales)
8. [Systemd service](#8-systemd-service)
9. [Pseudocódigo del flujo principal](#9-pseudocódigo-del-flujo-principal)
10. [Manejo de errores y resiliencia](#10-manejo-de-errores-y-resiliencia)
11. [Stubs para V2 (LoRa bridge y Vision agent)](#11-stubs-para-v2-lora-bridge-y-vision-agent)
12. [Plan de instalación en una Pi nueva (runbook)](#12-plan-de-instalación-en-una-pi-nueva-runbook)
13. [Decisiones a validar con hardware real](#13-decisiones-a-validar-con-hardware-real)
14. [Riesgos y trabajo futuro](#14-riesgos-y-trabajo-futuro)

---

## 1. Resumen ejecutivo

El **firmware del Raspberry Pi 5** (en adelante `agroflow-edge`) es el
agente Python que corre como `systemd` service en cada Pi 5 desplegado
en finca. Su única responsabilidad es ser la pieza *bisagra* entre el
hardware local (sensores I²C, GPIO de actuadores, cámara IMX500 vía CSI,
módulo DX-LR02 vía UART) y el broker MQTT central de AgroFlow. Publica
telemetría — lecturas de sensores de sistema, lecturas opcionales del
BME280 conectado en la propia Pi, eventos de la cámara IA y heartbeats
de salud — al broker, y se suscribe a tópicos de comando para accionar
actuadores locales cuando el backend lo ordena. Todo lo que publica
respeta literalmente los contratos definidos en
[`backend-blueprint.md`](./backend-blueprint.md) §9 y
[`data-model-spec.md`](./data-model-spec.md) §7.

Lo que el firmware **NO hace**: no toma decisiones de riego complejas
(las reglas viven en el backend, [`backend-blueprint.md`](./backend-blueprint.md) §11);
no procesa frames crudos de cámara (la inferencia corre dentro del
sensor IMX500, ver [`hardware-spec.md`](./hardware-spec.md) §3.4); no
implementa lógica de negocio multi-tenant (eso es del backend); no
persiste histórico a largo plazo (la base de datos del backend es la
única fuente de verdad para histórico). Un solo binario configurable
soporta los tres roles principales del Pi en el catálogo del backend —
`sensors`, `camera`, `multipurpose` — y los dos roles operacionales del
gateway LoRa, `backup` y `multipurpose`. La selección se hace por
variable de entorno `AGROFLOW_DEVICE_ROLE` leída al arrancar; los
subsistemas que no aplican al rol activo simplemente no se inicializan.

---

## 2. Setup del sistema operativo

### 2.1 Versión del OS

El sistema operativo recomendado es **Raspberry Pi OS Bookworm 64-bit
Lite** (Debian 12 derivado, sin escritorio gráfico, kernel 6.x). Las
razones son:

- **Sin escritorio.** El Pi vive en una caja IP67 sin monitor ni
  teclado. Cargar LXDE/Wayland es desperdiciar ~600 MB de RAM y ~2 GB
  de SD por software que nunca se va a renderizar.
- **64-bit (aarch64).** Los paquetes oficiales `imx500-tools` y
  `rpi-imx500-models` para la AI Camera (ver
  [`hardware-spec.md`](./hardware-spec.md) §3.4) requieren el ABI de 64
  bits. La Pi 5 además solo está soportada plenamente en builds de 64
  bits.
- **Bookworm.** Python 3.11 viene preinstalado, `picamera2` está en el
  index de APT, y `systemd` 252 incluye todas las directivas de
  hardening que se usan en §8.

### 2.2 Flasheo con Raspberry Pi Imager

El operario de despliegue usa la herramienta oficial **Raspberry Pi
Imager** (versión 1.8 o superior). En la pantalla de selección del SO,
elige *Raspberry Pi OS Lite (64-bit)* bajo *Raspberry Pi OS (other)*.
Antes de flashear, abre el menú **Edit Settings** (Ctrl+Shift+X o el
ícono de engranaje en macOS) y configura:

| Campo | Valor sugerido | Notas |
|---|---|---|
| Hostname | `agroflow-edge-XXXX` | `XXXX` = últimos 4 hex chars del serial de la Pi (visible en `/proc/cpuinfo`). |
| Username | `agroflow` | Usuario único del firmware; nunca `pi`. |
| Password | password fuerte aleatoria | No se usa después (login solo por llave) pero es requerido por el Imager. |
| Enable SSH | Sí, sólo con llave pública | Pegar la llave pública del operador de campo. |
| WiFi | SSID + password de la finca | País de la regulación radio = `CR` (o el que aplique). |
| Locale / Timezone | `America/Costa_Rica` | Configurable; coincide con la zona horaria del backend. |
| Keyboard layout | `us` o `latam` | Irrelevante en headless pero el Imager lo requiere. |

El objetivo de configurar todo desde el Imager es que la **Pi arranque
auto-conectada al WiFi y con SSH listo** — el técnico de campo no
necesita conectar monitor ni teclado en el primer boot.

### 2.3 Checklist de hardening en el primer boot

Tras el flasheo, el técnico hace SSH a la Pi y ejecuta el checklist
siguiente (este checklist se automatiza en el script `install.sh` de §12):

1. **Actualizar paquetes.** `sudo apt update && sudo apt upgrade -y`.
   Reiniciar si el kernel cambió.
2. **Endurecer SSH.** Crear `/etc/ssh/sshd_config.d/99-agroflow.conf`
   con:
   ```
   PasswordAuthentication no
   PermitRootLogin no
   ChallengeResponseAuthentication no
   ```
   Reiniciar `sshd` (`sudo systemctl restart ssh`).
3. **Firewall mínimo.**
   ```
   sudo apt install -y ufw
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw allow 22/tcp
   sudo ufw enable
   ```
   No se abre 1883/8883: el Pi es **cliente** MQTT, no servidor, así
   que sólo necesita egress hacia el broker del backend.
4. **Parches de seguridad automáticos.**
   ```
   sudo apt install -y unattended-upgrades apt-listchanges
   sudo dpkg-reconfigure -plow unattended-upgrades
   ```
   Validar que `/etc/apt/apt.conf.d/50unattended-upgrades` activa los
   orígenes `Debian-Security` y `Raspbian-Security`.
5. **Habilitar interfaces.** Vía `raspi-config nonint`:
   ```
   sudo raspi-config nonint do_i2c 0         # I²C para BME280
   sudo raspi-config nonint do_spi 0         # SPI reservado a futuro
   sudo raspi-config nonint do_serial_hw 0   # UART para DX-LR02
   sudo raspi-config nonint do_serial_cons 1 # consola serial OFF (deja el UART libre)
   sudo raspi-config nonint do_camera 0      # CSI para AI Camera
   ```
6. **RTC + NTP.** Verificar:
   ```
   sudo systemctl status systemd-timesyncd
   timedatectl status
   ```
   La Pi 5 tiene RTC interno pero requiere la batería opcional para
   mantener hora sin alimentación. NTP debe estar activo siempre que
   haya Internet — el firmware depende de `ts` en epoch UTC para todos
   los payloads (ver [`data-model-spec.md`](./data-model-spec.md) §7.1
   sobre el manejo de `ts=0` cuando no hay sync).
7. **Reiniciar** para aplicar interfaces y kernel.

### 2.4 Variables a configurar por dispositivo en este paso

En este punto **sólo** los siguientes datos son específicos del Pi
concreto: `hostname`, llave SSH del operador, credenciales WiFi de la
finca. Todo lo demás — credenciales MQTT, `device_id`, `org_id`,
`zone_id` — viene **después**, a través del flujo de provisioning del
backend descrito en §7. El boot diferenciado en dos pasos (OS-ready
primero, identidad AgroFlow segundo) permite tener "Pi en blanco"
preinstaladas en el almacén y solo reclamarlas cuando se asignan a una
finca.

---

## 3. Stack Python y dependencias

### 3.1 Tabla de bibliotecas

| Biblioteca | Versión recomendada | Licencia | Justificación frente a alternativas | Instalación |
|---|---|---|---|---|
| `paho-mqtt` | 2.1.x | EPL-2.0 / EDL-1.0 | Cliente MQTT oficial Eclipse; el backend (ver [`backend-blueprint.md`](./backend-blueprint.md) §4) ya usa el mismo cliente — minimiza divergencia de comportamiento (auto-reconexión, QoS 1 in-flight, will message). La API 2.x soporta integración nativa con `asyncio` vía `Client.loop_start` / `Client.loop_stop`. Alternativas: `gmqtt` (más async-pura pero menos mantenida); `aiomqtt` (wrapper sobre paho, capa extra que no aporta). | `pip install "paho-mqtt~=2.1"` |
| `psutil` | 5.9.x | BSD-3-Clause | Lectura portable de `cpu_percent`, `virtual_memory`, `disk_usage`, `net_io_counters`. Alternativa: parsear `/proc/*` a mano — más control pero más código y más bugs. `psutil` es de facto estándar en Python. | `pip install "psutil~=5.9"` |
| `python-dotenv` | 1.0.x | BSD-3-Clause | Lectura del `.env` con credenciales. Alternativa: `pydantic-settings`, que ya lo usa internamente; manejamos sólo `pydantic-settings` y dejamos `python-dotenv` como dependencia transitiva. | (transitiva) |
| `pydantic` + `pydantic-settings` | 2.7.x / 2.3.x | MIT | Validación de config (campos requeridos, tipos, defaults) y de payloads salientes (que coincidan con los schemas del backend). El backend ya usa Pydantic 2.x; consistencia. | `pip install "pydantic~=2.7" "pydantic-settings~=2.3"` |
| `structlog` | 24.x | MIT / Apache-2.0 | Logging estructurado en JSON, mismo formato que el backend (ver [`backend-blueprint.md`](./backend-blueprint.md) §16) — `journalctl -u agroflow-edge -o cat` produce líneas JSON que se pueden parsear con `jq`. Alternativa: `logging` stdlib con `JsonFormatter` custom; más código por menos features. | `pip install "structlog~=24.0"` |
| `gpiozero` | 2.x | BSD-3-Clause | Abstracción de alto nivel sobre `RPi.GPIO`/`lgpio`. Define `LED`, `Button`, `OutputDevice`, `DigitalOutputDevice` con cleanup automático en `atexit`. Mejor que tocar `RPi.GPIO` crudo (riesgo de dejar pines en estado indefinido). | `pip install "gpiozero~=2.0"` |
| `smbus2` | 0.4.x | MIT | I²C user-space sobre `/dev/i2c-1`. Necesario sólo si el Pi tiene BME280 conectado directamente (no por LoRa). Alternativa: `adafruit-circuitpython-bme280` (más completo pero arrastra `adafruit-blinka`). `smbus2` + parseo manual del datasheet del BME280 es suficiente y deja la dependencia mínima. | `pip install "smbus2~=0.4"` |
| `pyserial` | 3.5+ | BSD-3-Clause | UART para comunicarse con el DX-LR02 cuando el Pi opera como gateway LoRa (modo `backup`/`multipurpose`). De facto estándar. | `pip install "pyserial~=3.5"` |
| `picamera2` | preinstalado | BSD-2-Clause | Stack oficial nuevo de Raspberry Pi para CSI + IMX500. Incluido en Bookworm vía APT (`python3-picamera2`); no se instala desde pip por compatibilidad con `libcamera`. | `sudo apt install -y python3-picamera2` |
| `imx500-tools` / `rpi-imx500-models` | última de APT | varias (mayormente BSD/MIT, modelos sujetos a su propia licencia) | Cargan los modelos `.rpk` precompilados al IMX500. Sin estos paquetes, la cámara devuelve frames RGB pero no inferencia. | `sudo apt install -y imx500-tools rpi-imx500-models` |

### 3.2 Decisión obligatoria: `venv` vs paquetes del sistema

**Recomendación: `venv` aislado en `/opt/agroflow-edge/.venv`** con un
`requirements.txt` versionado en el repo del firmware. Razones:

- **Aislamiento de versiones.** Si Raspberry Pi OS sube `python3-psutil`
  de 5.9 a 6.0 (cambio incompatible) por un `apt upgrade`, el firmware
  no se rompe.
- **Reproducibilidad.** `pip install -r requirements.txt` produce el
  mismo árbol en cualquier Pi nueva.
- **Despliegue sin contaminar el sistema.** No instalamos `psutil` ni
  `paho-mqtt` con `apt` (esos sí afectarían a todo el sistema).
- **Excepción única:** `python3-picamera2` y los paquetes `imx500-*`
  **deben** instalarse vía APT porque dependen de `libcamera` y de
  drivers de kernel. El `venv` se crea con `python3 -m venv --system-site-packages /opt/agroflow-edge/.venv`
  para que el venv pueda importar `picamera2` del sistema sin duplicar
  la biblioteca.

### 3.3 Decisión sobre la versión de Python

Bookworm trae **Python 3.11** preinstalado. El firmware **no debe**
requerir compilar Python desde fuentes ni instalar `pyenv` ni
`conda` — eso multiplicaría el tiempo de bootstrap por 10 y aumenta el
riesgo de un Pi que arranque a medio configurar. Si en el futuro alguna
biblioteca exige 3.12+, la decisión correcta es **evaluar una
alternativa**, no migrar Python.

---

## 4. Arquitectura del firmware (visión)

### 4.1 Diagrama de bloques

```
┌─────────────────────────────── Raspberry Pi 5 ────────────────────────────────┐
│                                                                                │
│   ┌────────────────────────── agroflow-edge.service ───────────────────────┐  │
│   │                                                                          │  │
│   │   ┌────────────┐    ┌──────────────────┐    ┌─────────────────────┐   │  │
│   │   │ config.py  │───►│ main.py (asyncio │───►│ MqttClient          │   │  │
│   │   │ .env →     │    │  event loop)     │    │ (paho-mqtt 2.x)     │   │  │
│   │   │ Settings   │    └─────────┬────────┘    │                     │   │  │
│   │   └────────────┘              │             │   on_message ───┐   │   │  │
│   │                               │             │   publish() ◄───┼───┼── │  │
│   │   ┌────────────┐              │             └─────────────────┼───┘   │  │
│   │   │ structlog  │◄─── logs ────┤                               │       │  │
│   │   │ → journald │              │                               │       │  │
│   │   └────────────┘              │                               │       │  │
│   │                               ▼                               │       │  │
│   │              ┌────────┬─────────┬─────────┬─────────┐         │       │  │
│   │              │        │         │         │         │         │       │  │
│   │        ┌─────▼───┐ ┌──▼───┐ ┌───▼────┐ ┌──▼─────┐ ┌─▼──────┐ │       │  │
│   │        │heartbeat│ │ sys  │ │ bme280 │ │ vision │ │  lora  │ │       │  │
│   │        │  _loop  │ │ sens │ │ (opc.) │ │ agent  │ │ bridge │ │       │  │
│   │        │ (1/min) │ │_loop │ │ (5min) │ │ (stub) │ │ (stub) │ │       │  │
│   │        └────┬────┘ └──┬───┘ └───┬────┘ └───┬────┘ └────┬───┘ │       │  │
│   │             │         │         │          │           │     │       │  │
│   │             └─────────┴─────────┴──────────┴───────────┴─────┘       │  │
│   │                                  │ payloads JSON                      │  │
│   │                                  ▼                                    │  │
│   │                       ┌──────────────────────┐                        │  │
│   │                       │ command_subscriber   │◄─── tópicos /command   │  │
│   │                       │ (dispatcher → GPIO)  │                        │  │
│   │                       └──────────────────────┘                        │  │
│   │                                                                       │  │
│   └───────────────────────────────────────────────────────────────────────┘  │
│                                       │                                        │
│   I²C ◄── BME280   GPIO ◄── relé    UART ◄── DX-LR02    CSI ◄── AI Camera     │
└────────────────────────────────────────────────────────────────────────────────┘
                                        │ TLS MQTT 8883
                                        ▼
                              Mosquitto del backend
```

### 4.2 Modelo de concurrencia: `asyncio`

**Decisión:** un único proceso Python con un **event loop `asyncio`**.
No hilos manuales, no `multiprocessing`.

Justificación:

- `paho-mqtt` 2.x expone una API compatible con `asyncio` (el
  `loop_start()` corre el thread interno del cliente, y los callbacks
  `on_message` / `on_publish` pueden encolar a una `asyncio.Queue` que
  consume el loop principal). Esto evita crear un thread propio para
  MQTT y otro para cada sensor.
- Las cargas son **I/O-bound**: leer una vez por minuto un sensor I²C,
  una vez por minuto publicar un heartbeat, esperar comandos. No hay
  procesado de imágenes ni cómputo numérico que justifique threads.
- Único event loop = único stack de logging, único punto de
  `signal handler`, shutdown coordinado.
- Coste mínimo de RAM (~30 MB residente) — la Pi 5 tiene 4-8 GB; sobra.

Alternativa descartada: `threading.Thread` por subsistema. Funciona
pero requiere locks alrededor del `MqttClient.publish` para que no se
mezclen frames y arrastra mucho ruido de race conditions.

### 4.3 Subsistemas internos

| Subsistema | Archivo | Activo en rol | Cadencia / disparador |
|---|---|---|---|
| `mqtt_client` | `mqtt_client.py` | siempre | continuo (loop_start del paho) |
| `heartbeat_publisher` | `heartbeat.py` | siempre | 1/min |
| `system_sensor_collector` | `sensors/system.py` | `sensors`, `multipurpose` | 1/min |
| `bme280_reader` | `sensors/bme280.py` | `sensors`, `multipurpose` (si `bme280_enabled`) | 5/min (cada 5 min) |
| `vision_agent` | `vision_agent.py` | `camera` | reactivo (push por detección + digest 1/min) |
| `lora_bridge` | `lora_bridge.py` | `backup`, `multipurpose` (si DX-LR02 presente) | continuo (lectura UART) |
| `command_subscriber` | `command_handler.py` | siempre | reactivo (mensaje MQTT) |

### 4.4 Modo selector

Al arrancar, `main.py` lee `Settings.device_role` (uno de
`sensors | camera | backup | multipurpose`, alineado con
`DEVICE_ROLES` del modelo del backend, ver
[`src/agroflow/modules/devices/models.py`](../src/agroflow/modules/devices/models.py)).
Según el valor, **sólo construye las tasks que aplican**:

- `sensors` → heartbeat + system + opcionalmente BME280 + command_subscriber.
- `camera` → heartbeat + vision_agent + command_subscriber.
- `backup` → heartbeat + lora_bridge + command_subscriber (este Pi
  funciona como gateway puro que reempaqueta tráfico LoRa).
- `multipurpose` → todos los subsistemas habilitados por flag
  (`bme280_enabled`, `lora_bridge_enabled`, `vision_enabled`).

**Un solo binario, comportamiento configurable.** El firmware
distribuido es idéntico bit-a-bit en todas las Pi; lo que cambia es el
`.env`.

> Nota sobre nomenclatura: el rol `gateway` que aparece de manera
> informal en el cuerpo de la tarea **no es un valor del enum
> `DEVICE_ROLES`** del backend (que son
> `camera, sensors, irrigation, automation, backup, multipurpose` —
> ver `models.py`). Una Pi 5 con `Device.type='gateway'` se registra
> con `Device.role='backup'` o `'multipurpose'`, y es ese **rol** el
> que el firmware lee como `AGROFLOW_DEVICE_ROLE`. Cuando este
> documento dice "rol gateway" como abreviatura, refiere a "rol
> operacional de gateway LoRa", técnicamente codificado como
> `backup`/`multipurpose`.

---

## 5. Estructura de archivos del proyecto

El firmware vive en un **repositorio separado** sugerido
`firmware-pi5` (alternativa: subcarpeta `infra/edge/pi5/` del backend,
aceptable si se quiere monorepo). La estructura mínima del repo:

```
firmware-pi5/
├── README.md                          # quickstart + referencias a este doc
├── requirements.txt                   # versiones pineadas (pip install -r)
├── pyproject.toml                     # opcional, para ruff/mypy/pytest
├── .env.example                       # plantilla de credenciales (sin valores)
├── .gitignore                         # ignora .env, *.pyc, .venv/
├── systemd/
│   └── agroflow-edge.service          # unit file (ver §8)
├── install.sh                         # script de primera instalación (§12)
├── src/agroflow_edge/
│   ├── __init__.py                    # define FW_VERSION = "agroflow-edge/1.0.0"
│   ├── main.py                        # entrypoint async; arma tasks por rol
│   ├── config.py                      # Settings (pydantic-settings) → lee .env
│   ├── mqtt_client.py                 # wrapper async sobre paho-mqtt 2.x
│   ├── topics.py                      # builders de tópicos según §6
│   ├── payloads.py                    # constructores de payload JSON (§6)
│   ├── sensors/
│   │   ├── __init__.py
│   │   ├── base.py                    # interfaz Sensor (read() → Reading)
│   │   ├── system.py                  # cpu_load, cpu_temp, mem_free, disk_free, uptime_s, net_*
│   │   └── bme280.py                  # opcional, vía smbus2
│   ├── heartbeat.py                   # heartbeat_loop (1/min)
│   ├── command_handler.py             # suscriptor + dispatcher → GPIO
│   ├── lora_bridge.py                 # stub V1 (ver §11)
│   └── vision_agent.py                # stub V1 (ver §11)
└── tests/
    ├── __init__.py
    ├── test_config.py                 # validación de .env y defaults
    ├── test_payloads.py               # forma exacta de los JSON (§6)
    └── test_topics.py                 # builders de tópicos (UUID hex sin guiones)
```

Propósito de cada archivo:

- `README.md` — quickstart de 1 página: clonar, copiar `.env`, correr
  `install.sh`. Apunta a este documento como fuente de verdad.
- `requirements.txt` — pin exacto de las versiones de §3.1.
- `pyproject.toml` — opcional. Si existe, contiene config de `ruff`,
  `mypy` y `pytest`. **No define el paquete como instalable vía pip**
  (no es una librería).
- `.env.example` — esquema completo del `.env` (claves sin valores) para
  copiar a `.env`. Ver §7.4.
- `systemd/agroflow-edge.service` — copia bit-a-bit el bloque de §8.
- `install.sh` — script `bash` de instalación inicial (§12).
- `src/agroflow_edge/__init__.py` — sólo expone `FW_VERSION`, que el
  heartbeat publica como `fw` (ver §6 y §7.5 del data-model-spec).
- `src/agroflow_edge/main.py` — entrypoint `async def main()`; arma las
  tasks según `Settings.device_role`. Ver pseudocódigo en §9.
- `src/agroflow_edge/config.py` — `class Settings(BaseSettings)`. Carga
  el `.env`, valida tipos, defaults. Ver §7.4 para el esquema.
- `src/agroflow_edge/mqtt_client.py` — abstrae paho. Métodos
  `connect_with_retry()`, `publish_json()`, `subscribe_command()`,
  `disconnect_graceful()`.
- `src/agroflow_edge/topics.py` — funciones puras:
  `reading_topic(org_id, field_id, zone_id, sensor_id) → str`, etc. UUID
  → hex sin guiones (32 chars).
- `src/agroflow_edge/payloads.py` — constructores que devuelven `dict`
  ya validados con Pydantic; el caller los serializa a JSON con
  `json.dumps(..., separators=(',', ':'))` para payload compacto.
- `src/agroflow_edge/sensors/base.py` — interfaz común:
  `class Sensor(Protocol): async def read(self) -> Reading`.
- `src/agroflow_edge/sensors/system.py` — lecturas `cpu_load`,
  `cpu_temp`, `mem_free`, `disk_free`, `uptime_s`, `net_rx_kbps`,
  `net_tx_kbps` (ver [`data-model-spec.md`](./data-model-spec.md) §7.2).
- `src/agroflow_edge/sensors/bme280.py` — lectura del BME280 por I²C
  si está físicamente presente.
- `src/agroflow_edge/heartbeat.py` — `heartbeat_loop()` cada 60 s.
- `src/agroflow_edge/command_handler.py` — suscribe a los tópicos
  `command` de los actuadores del Pi y los traduce a acciones GPIO.
- `src/agroflow_edge/lora_bridge.py` / `vision_agent.py` — stubs V1.
- `tests/` — unit tests offline (sin hardware). El payload, los tópicos
  y la validación de config se pueden testear en CI sin tocar un Pi.

---

## 6. Contratos MQTT que el firmware debe respetar

Esta sección consolida los tópicos relevantes para la Pi 5 desde
[`backend-blueprint.md`](./backend-blueprint.md) §9.1 / §9.2 / §9.3 y
[`hardware-spec.md`](./hardware-spec.md) §6.2 / §6.4. Todos los `<...>`
son UUIDs **sin guiones** (32 chars hex). Todos los `ts` son
**epoch seconds UTC** (int).

### 6.1 Tabla maestra de tópicos del Pi 5

| Dirección | Tópico exacto | QoS | Retain | Cadencia | Payload (ejemplo) |
|---|---|---|---|---|---|
| `publish` | `agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading` | 0 | No | 1/min para sensores `system`; 1/5min para BME280 | `{"ts":1747680000,"v":42.3,"u":"°C","q":0}` |
| `publish` | `agroflow/<orgId>/<deviceId>/heartbeat` | 0 | No | **1/min** (Pi a corriente) [^hb-cadence] | `{"ts":1747680000,"uptime_s":12345,"fw":"agroflow-edge/1.0.0","ip":"192.168.1.42","rssi":null,"free_heap_b":184320,"reset_reason":"power_on"}` [^hb-payload] |
| `publish` | `agroflow/<orgId>/<deviceId>/log` | 0 | No | bajo demanda (errores) | `{"ts":1747680000,"level":"warn","msg":"i2c_read_timeout","module":"sensors.bme280"}` [^log-payload] |
| `publish` | `agroflow/<orgId>/<fieldId>/<zoneId>/<actuatorId>/state` | 1 | **Sí** | al actuar (transición) | `{"ts":1747680000,"state":"on","channel":0}` |
| `subscribe` | `agroflow/<orgId>/<fieldId>/<zoneId>/+/command` | 1 | No | reactivo | `{"cmd_id":"0190b2c5...","ts":1747680000,"action":"pulse","duration_s":120,"actor":{"type":"user","id":"..."}}` |

[^hb-cadence]: **Discrepancia detectada.**
[`backend-blueprint.md`](./backend-blueprint.md) §19.2 dice
"`heartbeat` cada 30 s" pero
[`data-model-spec.md`](./data-model-spec.md) §7.5 da una tabla más
granular que asigna **1/min para Pi de cualquier rol**. Este diseño
adopta el valor de §7.5 (más específico y más reciente), pero se deja
configurable vía `AGROFLOW_HEARTBEAT_INTERVAL_S` (default 60) para
poder bajar a 30 s sin redeploy si el backend lo requiere. **No
resolver aquí**: levantar la discrepancia con el responsable del
backend en la próxima revisión y unificar en un solo lugar canónico.

[^hb-payload]: **Discrepancia detectada.**
[`backend-blueprint.md`](./backend-blueprint.md) §9.3 muestra un
heartbeat con sólo `{ts, uptime_s, fw, ip}`;
[`data-model-spec.md`](./data-model-spec.md) §7.5 añade `rssi`,
`free_heap_b`, `reset_reason`. Este diseño publica el **superset de
§7.5**: para Pi, `rssi` es `null` (no aplica, no es radio), `free_heap_b`
se reporta como bytes libres de RAM total (no del heap V8/embedded —
semántica adaptada), `reset_reason` se infiere de `uname` y
`/proc/sys/kernel/random/boot_id` (ver §9). El backend tolera campos
extra; no perdemos compatibilidad.

[^log-payload]: El payload del tópico `log` no está literalmente
especificado en blueprint ni data-model-spec. Este diseño propone la
estructura mínima `{ts, level, msg, module}` siguiendo la convención
de logs estructurados de structlog y de los logs del backend
([`backend-blueprint.md`](./backend-blueprint.md) §16). Levantar como
TODO en el blueprint para que el suscriptor del backend persista a una
tabla `device_logs` con ese shape exacto.

### 6.2 Reglas de construcción de tópicos

- **UUIDs sin guiones, 32 hex lowercase.** Normalización canónica:
  `uuid.UUID(s).hex`. Las funciones de `topics.py` aceptan tanto
  `uuid.UUID` como `str` (con o sin guiones) y normalizan a hex.
- **Sólo `[a-z0-9-]`** está permitido en los segmentos. Cualquier otro
  carácter es bug.
- **`<orgId>` siempre presente.** Habilita ACL multi-tenant en
  Mosquitto (ver [`backend-blueprint.md`](./backend-blueprint.md) §9.4
  y [`infra/mosquitto/acl`](../infra/mosquitto/acl)).
- **Tópicos publicados a sensores que no son del Pi físico.** En modo
  gateway LoRa el Pi publica readings con `<sensorId>` que pertenecen
  a nodos MCU LoRa colgados de él, no a sensores del Pi. La ACL
  Mosquitto del Pi gateway debe incluir `agroflow/<orgId>/+/+/+/reading`
  como `write` por delegación (la ACL plantilla de
  [`infra/mosquitto/acl`](../infra/mosquitto/acl) ya lo contempla).

### 6.3 Mapeo `sensor_id` ↔ código de sensor canónico

El firmware **no conoce** la semántica de cada `sensor_id` UUID. La
relación `sensor_id → sensor_type` (`cpu_temp`, `cpu_load`, etc.) se
fija en el momento del provisioning: el backend, al hacer `claim`,
crea automáticamente los `Sensor` rows con `sensor_type` correcto a
partir del `template.sensor_blueprint`. Esos sensores se devuelven al
firmware como parte de la respuesta del claim (ver §7.1). El firmware
mantiene un mapa local `{sensor_type_code → sensor_id}` cargado del
`.env` (campos `AGROFLOW_SENSOR_CPU_TEMP_ID`, etc.) o de un
`sensors.json` adjunto al claim.

### 6.4 Validación pre-publish

Antes de publicar, el firmware **valida** el payload contra un modelo
Pydantic local (ver `payloads.py`) para garantizar que no se publica
basura malformada (caso típico: `psutil.cpu_percent()` devuelve `None`
durante el primer segundo después de boot). Si la validación falla,
**se loguea y se descarta**, no se publica. No se reintenta — la
próxima muestra dentro de 60 s reemplaza la perdida.

---

## 7. Provisioning del firmware (cómo recibe sus credenciales)

### 7.1 Flujo end-to-end

1. **Operario reclama el dispositivo desde la app.** La app hace
   `POST /v1/devices/claim` con `{claim_code, zone_id, name}` (ver
   [`src/agroflow/modules/devices/provisioning_service.py`](../src/agroflow/modules/devices/provisioning_service.py)
   método `claim`).
2. **Backend genera credenciales y responde.** El backend crea el
   `Device` row, genera `mqtt_username = "dev_" + device_id.hex[:12]`
   (12 hex chars), genera `mqtt_password` con
   `secrets.token_urlsafe(32)` (43 chars URL-safe), persiste el hash
   PBKDF2-SHA512 estilo Mosquitto (formato `$7$iters$salt$hash`, ver
   `devices/mqtt_password.py`), y devuelve a la app:

   ```json
   {
     "device": {
       "id": "0190b2c5e0c5...",
       "org_id": "...",
       "type": "pi",
       "role": "multipurpose",
       "transport": "wifi",
       ...
     },
     "sensors": [
       { "id": "...", "sensor_type": "cpu_temp", "unit": "°C", "name": null },
       { "id": "...", "sensor_type": "cpu_load", "unit": "%",  "name": null },
       ...
     ],
     "mqtt_username": "dev_0190b2c5e0c5",
     "mqtt_password": "<43-char-token>"
   }
   ```

   El `mqtt_password` se devuelve **una sola vez** (no se almacena en
   claro). Si se pierde, hay que rotar (`POST /v1/devices/{id}/rotate-credentials`).
3. **App pasa esas credenciales al Pi físico** por uno de los tres
   mecanismos siguientes.

### 7.2 Tres mecanismos de transferencia

| Mecanismo | Cuándo | Pros | Contras |
|---|---|---|---|
| **(1) SSH manual (MVP)** | V1 — siempre | Sin software extra; SSH ya está. | Requiere que el operario tenga acceso de red al Pi, y un cliente SSH. |
| **(2) QR físico (V2)** | Roadmap | El operario imprime un QR desde la app y se lo escanea al Pi con cámara USB temporal o lo pega vía SSH como argumento (`agroflow-edge claim --qr=...`). | Requiere cámara USB o cargar el script. |
| **(3) BLE provisioning (V3)** | Roadmap | El Pi expone GATT server temporal; la app móvil escribe las credenciales por Bluetooth y luego el Pi se apaga el GATT. Limpio, no requiere red local. | Implementar GATT server (bluez via `dbus-fast`), exposición temporal, autenticación BLE. |

**Para el MVP V1 sólo se implementa el mecanismo (1).** Los otros dos
se documentan como roadmap en §14.

### 7.3 Mecanismo (1) en detalle

El operario, tras el claim exitoso en la app, **abre una sesión SSH al
Pi físico** (que ya está en WiFi gracias al setup de §2) y pega las
credenciales en `/opt/agroflow-edge/.env`. La app puede generar un
`scp`/`ssh` ya formateado para reducir errores tipográficos. El operario
entonces hace:

```
sudo systemctl restart agroflow-edge
```

y verifica con `sudo systemctl status` que el servicio queda `active
(running)` y no en `restart loop`.

### 7.4 Esquema del `.env`

```ini
# Identidad del device (viene del claim del backend)
AGROFLOW_DEVICE_ID=0190b2c5e0c54d2f8a3b7c1e5d9f0a11
AGROFLOW_ORG_ID=0190a1b2c3d4e5f60718293a4b5c6d7e
AGROFLOW_ZONE_ID=0190f1e2d3c4b5a69788776655443322

# Field id (zona padre); el backend lo expone vía /v1/zones/{id} si no
# vino en el claim. Necesario para los tópicos de reading.
AGROFLOW_FIELD_ID=0190feedfacecafebeef0000baadf00d

# Rol del firmware (uno de: sensors, camera, backup, multipurpose)
AGROFLOW_DEVICE_ROLE=multipurpose

# Broker MQTT (del backend; el backend expone la URL pública vía /v1/me)
AGROFLOW_MQTT_HOST=mqtt.agroflow.dev
AGROFLOW_MQTT_PORT=8883
AGROFLOW_MQTT_USERNAME=dev_0190b2c5e0c5
AGROFLOW_MQTT_PASSWORD=<43-char-token-del-claim>
AGROFLOW_MQTT_TLS=true
AGROFLOW_MQTT_TLS_CA_FILE=/etc/ssl/certs/ca-certificates.crt
AGROFLOW_MQTT_CLIENT_ID=agroflow-edge-0190b2c5e0c5

# Cadencias (segundos)
AGROFLOW_SENSOR_INTERVAL_S=60
AGROFLOW_BME280_INTERVAL_S=300
AGROFLOW_HEARTBEAT_INTERVAL_S=60

# Subsistemas opcionales (sólo se cargan si están en true)
AGROFLOW_BME280_ENABLED=false
AGROFLOW_VISION_ENABLED=false
AGROFLOW_LORA_BRIDGE_ENABLED=false

# IDs de sensores físicos (vienen del claim como parte de `sensors[]`)
# Mapean código canónico → UUID. Sin guiones (32 hex).
AGROFLOW_SENSOR_CPU_TEMP_ID=...
AGROFLOW_SENSOR_CPU_LOAD_ID=...
AGROFLOW_SENSOR_MEM_FREE_ID=...
AGROFLOW_SENSOR_DISK_FREE_ID=...
AGROFLOW_SENSOR_UPTIME_S_ID=...
AGROFLOW_SENSOR_NET_RX_KBPS_ID=...
AGROFLOW_SENSOR_NET_TX_KBPS_ID=...
AGROFLOW_SENSOR_AIR_TEMP_ID=          # opcional, si BME280 conectado
AGROFLOW_SENSOR_HUMIDITY_ID=          # opcional
AGROFLOW_SENSOR_PRESSURE_ID=          # opcional
AGROFLOW_SENSOR_VISION_EVENT_ID=      # opcional, si AI Camera presente

# Actuador (opcional, V1 soporta máximo 1)
AGROFLOW_ACTUATOR_ID=
AGROFLOW_ACTUATOR_GPIO_PIN=17
AGROFLOW_ACTUATOR_CHANNEL=0

# Observabilidad
AGROFLOW_LOG_LEVEL=INFO
```

### 7.5 Permisos del `.env`

```
sudo chown agroflow:agroflow /opt/agroflow-edge/.env
sudo chmod 600 /opt/agroflow-edge/.env
```

`0600` deja el archivo legible **sólo** por el user `agroflow`.
`systemd` corre el service como ese mismo user (ver §8), así que el
firmware puede leerlo pero ningún otro user del sistema sí. La password
del broker queda en texto plano en disco — esto es una limitación
asumida del MVP, documentada en §14 (trabajo futuro: keyring/TPM).

### 7.6 Re-provisioning (rotación de credenciales)

Cuando el backend rota la password MQTT del Pi vía `POST
/v1/devices/{id}/rotate-credentials` (ver
[`notas-pre-hardware.md`](../notas-pre-hardware.md) sobre la limitación
actual del endpoint, que **no sincroniza el broker** automáticamente
en entornos managed), el flujo manual es:

1. Operador recibe la nueva password (en claro, una vez) en la
   respuesta del endpoint.
2. Operador hace SSH al Pi.
3. Edita `/opt/agroflow-edge/.env` y reemplaza el valor de
   `AGROFLOW_MQTT_PASSWORD`.
4. `sudo systemctl restart agroflow-edge`.
5. Verifica `journalctl -u agroflow-edge -f` que se reconectó al broker.

**El firmware no detecta rotación automáticamente en V1.** Esto es
una limitación conocida; documentada en §14.

---

## 8. Systemd service

### 8.1 Archivo `/etc/systemd/system/agroflow-edge.service`

```ini
[Unit]
Description=AgroFlow Edge Agent
Documentation=https://github.com/<org>/firmware-pi5
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=agroflow
Group=agroflow
WorkingDirectory=/opt/agroflow-edge
EnvironmentFile=/opt/agroflow-edge/.env
ExecStart=/opt/agroflow-edge/.venv/bin/python -m agroflow_edge.main
Restart=always
RestartSec=5

# Output
StandardOutput=journal
StandardError=journal

# Hardening
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/agroflow-edge/var
PrivateTmp=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

# I/O necesario (I²C, GPIO, UART, video)
SupplementaryGroups=i2c gpio dialout video

[Install]
WantedBy=multi-user.target
```

### 8.2 Justificación de cada directiva

- **`After=network-online.target` + `Wants=`** — el firmware necesita
  TCP/IP listo para conectar al broker. Sin esto, en un boot frío
  intenta conectar antes de tener WiFi y entra en restart loop hasta
  que la red levante.
- **`Type=simple`** — `main.py` corre en foreground. No hace
  *double-fork*; deja que systemd haga la supervisión.
- **`User=agroflow`** — el firmware corre como user no-privilegiado
  creado en `install.sh` (§12). Necesita pertenecer a los grupos
  `i2c`, `gpio`, `dialout` (UART) y `video` (CSI) para acceder a los
  dispositivos sin sudo.
- **`EnvironmentFile=`** — `systemd` parsea el `.env` y expone cada
  variable al proceso. `pydantic-settings` las recoge sin necesidad de
  `python-dotenv` extra.
- **`Restart=always` + `RestartSec=5`** — si el proceso crashea,
  systemd lo reinicia con 5 s de espera. Combinado con
  `StartLimitBurst` por default, si crashea > 5 veces en 60 s systemd
  lo deshabilita y eso aparece en el `status` (alerta de ops).
- **`NoNewPrivileges=true`** — proceso no puede ejecutar binarios
  setuid. Bloquea escaladas si una dependencia se compromete.
- **`ProtectSystem=strict`** — `/`, `/usr` montados read-only para el
  proceso. Sólo `ReadWritePaths=/opt/agroflow-edge/var` queda
  escribible (para buffers, cache de DB local si se añade).
- **`ProtectHome=true`** — `/home`, `/root`, `/run/user` inaccesibles.
- **`PrivateTmp=true`** — namespace `/tmp` privado, no se puede leer
  basura de otros procesos.
- **`ProtectKernelTunables` / `Modules` / `ControlGroups`** —
  endurecimiento adicional.
- **`RestrictAddressFamilies`** — el proceso sólo abre sockets de las
  familias listadas. No puede abrir AF_BLUETOOTH ni AF_PACKET, etc.
- **`SupplementaryGroups`** — grupos extra. Sin esto el user
  `agroflow` no puede leer `/dev/i2c-1`, ni el UART, ni los GPIO.

### 8.3 Comandos operativos

```
# Habilitar al boot + arrancar ahora
sudo systemctl enable --now agroflow-edge

# Ver estado actual
sudo systemctl status agroflow-edge

# Tail de logs en vivo
sudo journalctl -u agroflow-edge -f

# Últimas N líneas
sudo journalctl -u agroflow-edge -n 100 --no-pager

# Logs estructurados como JSON (structlog)
sudo journalctl -u agroflow-edge -o cat | jq .

# Filtrar por nivel
sudo journalctl -u agroflow-edge -p err -n 50

# Reiniciar tras editar .env
sudo systemctl restart agroflow-edge
```

### 8.4 Cómo verificar que el firmware está sano (sin abrir la caja)

1. `systemctl status agroflow-edge` → `active (running)` y uptime > 5 min.
2. `journalctl -u agroflow-edge -n 20` no muestra errores.
3. Desde el backend, hacer `GET /v1/devices/{id}` y verificar que
   `last_seen_at` está a < 2 min de `now()` (el heartbeat 1/min lo
   actualiza).
4. Suscribirse por MQTT a `agroflow/<orgId>/<deviceId>/heartbeat` y ver
   que llegan mensajes.

---

## 9. Pseudocódigo del flujo principal

> **Importante**: lo que sigue **no es código Python ejecutable**. Son
> bloques estructurales con nombres de funciones, parámetros, y orden
> de operaciones, suficientes para que el implementador del día N+
> traduzca a Python real sin tomar decisiones de diseño. Comentarios
> de tipo `// ...` indican intención, no sintaxis Python.

### 9.1 `main.py`

```
FW_VERSION = "agroflow-edge/1.0.0"   // ver __init__.py

async def main():
    config = load_config_from_env()                 // pydantic-settings
    setup_logging(level=config.log_level)           // structlog → journald
    log = get_logger("main")
    log.info("agroflow_edge_starting",
             role=config.device_role,
             device_id=config.device_id,
             fw_version=FW_VERSION)

    mqtt = MqttClient(config)
    await mqtt.connect_with_retry()                 // backoff exp 1→60 s

    tasks = []
    tasks.append( heartbeat_loop(mqtt, config,
                                 interval_s=config.heartbeat_interval_s) )

    if config.device_role in ("sensors", "multipurpose"):
        tasks.append( system_sensor_loop(mqtt, config,
                                         interval_s=config.sensor_interval_s) )
        if config.bme280_enabled:
            tasks.append( bme280_loop(mqtt, config,
                                      interval_s=config.bme280_interval_s) )

    if config.device_role == "camera" or
       (config.device_role == "multipurpose" and config.vision_enabled):
        tasks.append( vision_agent_loop(mqtt, config) )       // STUB V1

    if config.device_role in ("backup", "multipurpose") and
       config.lora_bridge_enabled:
        tasks.append( lora_bridge_loop(mqtt, config) )        // STUB V1

    tasks.append( command_subscriber(mqtt, config) )

    setup_signal_handlers(mqtt, tasks)              // SIGTERM, SIGINT
    await asyncio.gather(*tasks, return_exceptions=False)
```

### 9.2 `MqttClient.connect_with_retry()`

```
class MqttClient:
    def __init__(self, config):
        self.config = config
        self._paho = paho.mqtt.client.Client(
            client_id=config.mqtt_client_id,
            protocol=MQTTv311,
            transport="tcp",
        )
        self._paho.username_pw_set(config.mqtt_username, config.mqtt_password)
        if config.mqtt_tls:
            self._paho.tls_set(ca_certs=config.mqtt_tls_ca_file)
        // Last-will: publica un heartbeat de muerte al desconectar abruptamente.
        will_topic   = heartbeat_topic(config.org_id, config.device_id)
        will_payload = json.dumps({
            "ts": 0, "uptime_s": 0, "fw": FW_VERSION,
            "ip": null, "rssi": null, "free_heap_b": 0,
            "reset_reason": "unexpected_disconnect"
        })
        self._paho.will_set(will_topic, will_payload, qos=0, retain=False)
        self._inbound = asyncio.Queue(maxsize=1000)
        self._paho.on_message = self._on_message    // encola al asyncio queue
        self._paho.on_connect = self._on_connect
        self._paho.on_disconnect = self._on_disconnect

    async def connect_with_retry(self):
        delay = 1
        while True:
            try:
                self._paho.connect(self.config.mqtt_host,
                                   self.config.mqtt_port,
                                   keepalive=60)
                self._paho.loop_start()             // thread interno de paho
                log.info("mqtt_connected", host=self.config.mqtt_host)
                return
            except Exception as e:
                log.warning("mqtt_connect_failed",
                            attempt_delay_s=delay, error=str(e))
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)          // 1, 2, 4, ... 60 s

    async def publish_json(self, topic, payload_dict, qos=0, retain=False):
        body = json.dumps(payload_dict, separators=(",", ":"))
        info = self._paho.publish(topic, body, qos=qos, retain=retain)
        // para QoS 1 esperar PUBACK con timeout; QoS 0 fire-and-forget.

    async def subscribe(self, topic_filter, qos=1):
        self._paho.subscribe(topic_filter, qos=qos)

    async def messages(self):                       // async generator
        while True:
            msg = await self._inbound.get()
            yield msg
```

### 9.3 `heartbeat_loop()`

```
async def heartbeat_loop(mqtt, config, interval_s):
    topic = heartbeat_topic(config.org_id, config.device_id)
    boot_id = read_boot_id()                        // /proc/sys/kernel/random/boot_id
    reset_reason = infer_reset_reason()             // ver §10
    start_monotonic = time.monotonic()
    while True:
        payload = {
            "ts": int(time.time()),
            "uptime_s": int(time.monotonic() - start_monotonic),
            "fw": FW_VERSION,
            "ip": detect_primary_ipv4(),            // psutil.net_if_addrs()
            "rssi": null,                           // Pi no es radio; ver §6 nota
            "free_heap_b": int(psutil.virtual_memory().available),
            "reset_reason": reset_reason,
        }
        await mqtt.publish_json(topic, payload, qos=0, retain=False)
        await asyncio.sleep(interval_s)
```

### 9.4 `system_sensor_loop()`

```
SYSTEM_SENSORS = [
    // (env_var_name_for_id,        sensor_type_code, reader_fn,                    unit)
    ("sensor_cpu_temp_id",          "cpu_temp",      read_cpu_temp_celsius,        "°C"),
    ("sensor_cpu_load_id",          "cpu_load",      read_cpu_load_percent,        "%"),
    ("sensor_mem_free_id",          "mem_free",      read_mem_free_mib,            "MiB"),
    ("sensor_disk_free_id",         "disk_free",     read_disk_free_mib,           "MiB"),
    ("sensor_uptime_s_id",          "uptime_s",      read_uptime_s,                "s"),
    ("sensor_net_rx_kbps_id",       "net_rx_kbps",   read_net_rx_kbps,             "kbps"),
    ("sensor_net_tx_kbps_id",       "net_tx_kbps",   read_net_tx_kbps,             "kbps"),
]

async def system_sensor_loop(mqtt, config, interval_s):
    consecutive_errors = {code: 0 for (_, code, _, _) in SYSTEM_SENSORS}
    while True:
        ts = int(time.time())
        for (env_id_key, code, reader_fn, unit) in SYSTEM_SENSORS:
            sensor_id = getattr(config, env_id_key)
            if not sensor_id:
                continue
            topic = reading_topic(config.org_id, config.field_id,
                                  config.zone_id, sensor_id)
            try:
                value = reader_fn()
            except Exception as e:
                consecutive_errors[code] += 1
                log.warning("sensor_read_failed", code=code, error=str(e))
                if consecutive_errors[code] >= 3:
                    // publicar lectura con q=8 (out of range / hw error)
                    payload = {"ts": ts, "v": null, "u": unit, "q": 8}
                    await mqtt.publish_json(topic, payload, qos=0)
                continue
            consecutive_errors[code] = 0
            payload = {"ts": ts, "v": round(value, 2), "u": unit, "q": 0}
            await mqtt.publish_json(topic, payload, qos=0)
        await asyncio.sleep(interval_s)
```

### 9.5 `bme280_loop()`

```
async def bme280_loop(mqtt, config, interval_s):
    bus = smbus2.SMBus(1)                           // I²C bus 1
    bme = BME280(bus, address=0x76)
    bme.begin()
    // descartar primera muestra (sensor caliente al despertar, §7.1 data-model)
    _ = bme.read()
    consecutive_errors = 0
    while True:
        ts = int(time.time())
        try:
            t_c, hr_pct, p_hpa = bme.read()
        except Exception as e:
            consecutive_errors += 1
            log.warning("bme280_read_failed", error=str(e))
            if consecutive_errors >= 3:
                await publish_log(mqtt, config, level="error",
                                  msg="bme280_unreadable", module="sensors.bme280")
            await asyncio.sleep(interval_s)
            continue
        consecutive_errors = 0
        q_hr = 8 if (hr_pct < 0 or hr_pct > 100) else 0    // §7.1: no clamp
        // publicar 3 mensajes (uno por sensor lógico)
        await publish_reading(mqtt, config, "sensor_air_temp_id", round(t_c, 2),  "°C",  0)
        await publish_reading(mqtt, config, "sensor_humidity_id", round(hr_pct, 2), "%RH", q_hr)
        await publish_reading(mqtt, config, "sensor_pressure_id", round(p_hpa, 0), "hPa", 0)
        await asyncio.sleep(interval_s)
```

### 9.6 `command_subscriber()`

```
async def command_subscriber(mqtt, config):
    // Suscribir al wildcard de todos los actuadores de la zona.
    topic_filter = f"agroflow/{config.org_id}/{config.field_id}/{config.zone_id}/+/command"
    await mqtt.subscribe(topic_filter, qos=1)
    log.info("command_subscriber_listening", filter=topic_filter)
    async for msg in mqtt.messages():
        // msg.topic = "agroflow/<o>/<f>/<z>/<actuatorId>/command"
        actuator_id = parse_actuator_id_from_topic(msg.topic)
        try:
            payload = json.loads(msg.payload)
            cmd = CommandPayload.model_validate(payload)   // pydantic
        except Exception as e:
            log.warning("command_invalid", topic=msg.topic, error=str(e))
            continue

        if actuator_id != config.actuator_id:
            // No es para nuestro actuador (V1 soporta 1; ver §14 trabajo futuro).
            continue

        await dispatch_command(mqtt, config, cmd)

async def dispatch_command(mqtt, config, cmd):
    if cmd.action == "pulse":
        await actuator_pulse(config, duration_s=cmd.duration_s)
        new_state = "off"   // tras pulso vuelve a off
    elif cmd.action == "on":
        await actuator_on(config)
        new_state = "on"
    elif cmd.action == "off":
        await actuator_off(config)
        new_state = "off"
    else:
        log.warning("command_unknown_action", action=cmd.action)
        return
    state_topic = state_topic_for(config.org_id, config.field_id,
                                  config.zone_id, config.actuator_id)
    await mqtt.publish_json(
        state_topic,
        {"ts": int(time.time()), "state": new_state, "channel": config.actuator_channel},
        qos=1, retain=True,
    )
    log.info("command_executed",
             cmd_id=cmd.cmd_id, action=cmd.action, new_state=new_state)
```

### 9.7 `setup_signal_handlers()` (graceful shutdown)

```
def setup_signal_handlers(mqtt, tasks):
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(_shutdown(mqtt, tasks)))

async def _shutdown(mqtt, tasks):
    log.info("shutdown_initiated")
    // publicar último heartbeat con reset_reason="shutdown"
    final_hb = build_heartbeat_payload(reset_reason="shutdown")
    final_topic = heartbeat_topic(config.org_id, config.device_id)
    await mqtt.publish_json(final_topic, final_hb, qos=0)
    // cancelar todas las tasks
    for t in tasks: t.cancel()
    // desconectar MQTT limpiamente (DISCONNECT, no abort)
    await mqtt.disconnect_graceful()
    sys.exit(0)
```

---

## 10. Manejo de errores y resiliencia

Política por categoría de fallo.

### 10.1 Pérdida de conexión MQTT

- `paho-mqtt` detecta la caída vía `on_disconnect` callback.
- El cliente intenta **auto-reconectar con backoff exponencial**:
  `1, 2, 4, 8, 16, 32, 60, 60, 60, ...` (capped a 60 s). El backoff lo
  implementa `MqttClient.connect_with_retry`; en operación, paho
  además gestiona reintentos cortos por su cuenta.
- Durante la desconexión, los **sensores siguen recolectando** y
  encolan los payloads en un buffer en memoria (`asyncio.Queue` con
  `maxsize=1000`). Cuando se llena, **se descarta el más viejo** (FIFO
  drop). Esto es aceptable porque para `sensor/reading` el contrato
  ya es QoS 0 — pérdidas ocasionales están dentro del contrato (ver
  [`backend-blueprint.md`](./backend-blueprint.md) §9.2: *"Volumen
  alto; pérdidas ocasionales OK"*).
- Al reconectar, el firmware vacía el buffer publicando los mensajes
  pendientes (todos con su `ts` original, no `now()`).

### 10.2 Pérdida de WiFi / Internet

- Mismo mecanismo que §10.1 — `paho` detecta la caída TCP y dispara
  `on_disconnect`. No hay que escribir lógica extra.
- Si el operador quiere distinguir "broker caído" vs "Internet caído",
  el log estructurado del `on_disconnect` incluye el `rc` (return
  code) de MQTT, que es 7 para timeout y otros para errores
  específicos.

### 10.3 Error al leer un sensor (I²C, UART, file `/proc`)

- Loguear `warning` con `code` y `error`.
- **No abortar el loop.** El próximo tick lo reintenta.
- Tras **3 fallos consecutivos** del mismo sensor: publicar una
  lectura con `v: null, q: 8` (out of range / hw error, ver
  [`data-model-spec.md`](./data-model-spec.md) §7.6) y publicar un
  log a `agroflow/<org>/<dev>/log` con `level="error"`. Esto le da
  visibilidad al backend para alertar.
- Tras **20 fallos consecutivos**: reducir la frecuencia de polling
  de ese sensor a 1/10 min (de 1/min) hasta que vuelva a leer ok.
  Esto evita inundar logs si el sensor está físicamente desconectado.

### 10.4 Disco lleno

- En cada ciclo del `system_sensor_loop` se lee `disk_free`. Si baja
  de **100 MiB**: publicar a `agroflow/<org>/<dev>/log` con
  `level="critical"` y mensaje `disk_low`.
- **No intentar limpiar nada** automáticamente. La limpieza es
  responsabilidad de ops. El firmware sólo señala.
- Si el disco se llena al 100% y `journald` falla, el firmware no
  puede loguear; systemd captura el crash y lo reinicia. La alerta
  llegará por `last_seen_at` no actualizándose.

### 10.5 Reloj desincronizado

- En el primer ciclo, comprobar `systemd-timesyncd` (vía
  `timedatectl show`). Si `NTPSynchronized=no` y `time.time() <
  1_700_000_000` (heurística: año < 2023), el firmware **publica el
  payload con `ts=0`** según [`data-model-spec.md`](./data-model-spec.md)
  §7.1, y el backend rellena `ts = received_at` marcando `q=2` (clock
  not synced).
- Una vez sincronizado, vuelve a usar `int(time.time())` normal.

### 10.6 BME280 reporta valor imposible (HR > 100, P = 0, T fuera de rango)

- Para HR: publicar el valor literal **igual**, con `q=8` (out of
  range, no clamp). Ver §7.1 del data-model: *"el backend mantiene el
  valor (no clamp) pero sube q=8"*.
- Para P = 0: **no publicar** (lectura inválida por I²C corrupto, ver
  §7.1: *"Firmware no debe enviarlo"*). En su lugar, log a `.../log`
  con `module="sensors.bme280"`.
- Para T fuera de rango (-40..85 °C según datasheet): publicar con
  `q=8`.

### 10.7 Crash del proceso Python

- `systemd` lo reinicia automáticamente (`Restart=always`,
  `RestartSec=5`).
- Si crashea > 5 veces en 60 s, systemd lo deshabilita por
  `StartLimitBurst`. `systemctl status` mostrará el estado `failed
  (start-limit-hit)` que debe alertar a ops vía monitoreo de
  `last_seen_at`.
- Antes del exit por excepción no atrapada, structlog vuelca el
  `traceback` completo a journald.

### 10.8 `reset_reason` semántico

El campo `reset_reason` del heartbeat (ver §6) se infiere en el primer
heartbeat tras el boot del proceso:

- Si `/proc/sys/kernel/random/boot_id` cambió respecto al guardado en
  `/opt/agroflow-edge/var/last_boot_id` → `power_on` (boot del SO
  reciente).
- Si no cambió → `crash` (boot del SO igual, pero proceso reiniciado;
  systemd lo levantó tras crash).
- Si el firmware salió por SIGTERM → en el shutdown handler publica un
  heartbeat final con `reset_reason="shutdown"` (ver §9.7).
- Si paho-mqtt manda el LWT (Last-Will-Testament) porque el TCP cayó
  sin DISCONNECT clean → el LWT publica `reset_reason="unexpected_disconnect"`
  (ver §9.2).

---

## 11. Stubs para V2 (LoRa bridge y Vision agent)

### 11.1 Propósito de los stubs

Estos dos componentes representan trabajo grande (modelado de tramas
binarias LoRa con CRC; integración picamera2 + IMX500 + carga de
modelos `.rpk`) que **excede el scope del V1 del firmware**. En lugar
de dejarlos fuera del repo, se incluyen como **stubs intencionales**:
sus archivos existen, sus funciones tienen la firma correcta, pero el
cuerpo solo loguea "not implemented in V1" y duerme. Esto permite que
el V1 ya tenga listo el switching por `device_role`, y que V2
implemente el contenido **sin tocar la arquitectura ni `main.py`**.

### 11.2 `lora_bridge.py` (stub V1)

```
// Diseño detallado completo: hardware-spec.md §6.3.
async def lora_bridge_loop(mqtt, config):
    log.warning("lora_bridge_stub",
                msg="LoRa bridge not implemented in V1",
                roadmap_ref="hardware-spec.md §6.3")
    while True:
        await asyncio.sleep(3600)
```

**Dependencias adicionales para V2** (no se instalan en V1):

- `pyserial` (ya en `requirements.txt` por si acaso).
- Una librería de CRC-16/CCITT (la trama LoRa lleva CRC al final, ver
  [`hardware-spec.md`](./hardware-spec.md) §6.3 tabla de estructura).
- Cache local SQLite (`sqlite3` stdlib) para
  `device_serial → (orgId, fieldId, zoneId, deviceId)` y
  `sensor_id_hash → sensorId`, alimentado en el claim.

**Referencias canónicas:**

- Trama binaria, CRC y re-mapeo a MQTT: [`hardware-spec.md`](./hardware-spec.md) §6.3.
- Telemetría operacional LoRa que el gateway publica:
  [`data-model-spec.md`](./data-model-spec.md) §7.4 (`rssi`, `snr`,
  `lora_link`, `lora_duty_cycle`).
- Decisión de no soportar comandos en tiempo real sobre LoRa:
  [`hardware-spec.md`](./hardware-spec.md) §6.4 (Class-A windows; TTL
  60 min).

### 11.3 `vision_agent.py` (stub V1)

```
// Diseño detallado completo: hardware-spec.md §6.2 + data-model-spec.md §7.3.
async def vision_agent_loop(mqtt, config):
    log.warning("vision_agent_stub",
                msg="AI Camera pipeline not implemented in V1",
                roadmap_ref="hardware-spec.md §6.2")
    while True:
        await asyncio.sleep(3600)
```

**Dependencias adicionales para V2** (vienen vía APT, no `requirements.txt`):

- `python3-picamera2`.
- `imx500-tools` y `rpi-imx500-models` (incluye `.rpk` de
  MobileNet-SSD-v2 referenciado en
  [`data-model-spec.md`](./data-model-spec.md) §7.3).

**Referencias canónicas:**

- Contrato MQTT del evento de inferencia (tópico, payload con
  `model`, `model_rev`, `detections[]`, `frame_id`, `img_ref`):
  [`hardware-spec.md`](./hardware-spec.md) §6.2 y
  [`data-model-spec.md`](./data-model-spec.md) §7.3.
- JSON Schema de validación que aplica el subscriber del backend:
  [`data-model-spec.md`](./data-model-spec.md) §7.3 (bloque
  `value_schema`).
- Política de qué NO debe enviarse (frames crudos, tensors brutos,
  más de 32 detecciones): [`data-model-spec.md`](./data-model-spec.md) §7.3.
- Subida opcional de imagen recortada a `POST /v1/media/assets` y
  referencia por `img_ref`: [`hardware-spec.md`](./hardware-spec.md) §3.4.

### 11.4 Validación de stubs

Los tests `tests/test_stubs.py` verifican que:

1. Cada función stub existe con la firma esperada
   (`async def lora_bridge_loop(mqtt, config)`).
2. Cuando se invoca, loguea `"_stub"` y no lanza excepción.
3. `main.py` los activa según el `device_role` correctamente (mock
   del MqttClient).

Cuando V2 implemente el cuerpo real, los tests se actualizan; el
contrato de invocación queda fijado por el V1.

---

## 12. Plan de instalación en una Pi nueva (runbook)

### 12.1 Pre-condiciones

- Pi 5 ya flasheada con los pasos de §2 (OS-ready: WiFi configurado,
  SSH por llave, user `agroflow` creado, interfaces I²C/UART/CSI
  habilitadas).
- Operador con acceso SSH al Pi.
- Pi tiene Internet (verificable con `ping -c 3 mqtt.agroflow.dev`).
- Operador tiene credenciales MQTT del claim (output de `POST
  /v1/devices/claim`).

### 12.2 Script `install.sh` (pseudocódigo)

> No implementable: muestra los pasos en orden y los comandos
> aproximados. El script real es `bash` que vive en
> `firmware-pi5/install.sh` del repo.

```
# install.sh, ejecutado por el user `agroflow` con sudo cuando aplica.
# Idempotente: re-ejecutarlo no debe romper una instalación previa.

set -euo pipefail

echo "[1/12] Actualizando paquetes del sistema..."
sudo apt update
sudo apt install -y python3-venv python3-pip git i2c-tools curl

echo "[2/12] Creando user agroflow si no existe..."
if ! id agroflow >/dev/null 2>&1; then
  sudo useradd -m -s /bin/bash agroflow
  sudo usermod -aG i2c,gpio,dialout,video agroflow
fi

echo "[3/12] Creando /opt/agroflow-edge..."
sudo mkdir -p /opt/agroflow-edge
sudo chown agroflow:agroflow /opt/agroflow-edge

echo "[4/12] Clonando firmware..."
cd /opt/agroflow-edge
sudo -u agroflow git clone https://github.com/<org>/firmware-pi5.git .

echo "[5/12] Creando virtualenv (con system-site-packages para picamera2)..."
sudo -u agroflow python3 -m venv --system-site-packages .venv

echo "[6/12] Instalando dependencias Python..."
sudo -u agroflow .venv/bin/pip install --upgrade pip
sudo -u agroflow .venv/bin/pip install -r requirements.txt

echo "[7/12] Instalando paquetes de la AI Camera (vía APT, no pip)..."
sudo apt install -y python3-picamera2 imx500-tools rpi-imx500-models

echo "[8/12] Creando directorios de runtime..."
sudo -u agroflow mkdir -p var/   # buffers, cache, last_boot_id

echo "[9/12] Configurando .env..."
if [ ! -f .env ]; then
  sudo -u agroflow cp .env.example .env
  sudo chmod 600 .env
  sudo chown agroflow:agroflow .env
  echo ""
  echo "  >>> EDITAR /opt/agroflow-edge/.env con las credenciales del claim:"
  echo "      AGROFLOW_DEVICE_ID, AGROFLOW_ORG_ID, AGROFLOW_ZONE_ID,"
  echo "      AGROFLOW_FIELD_ID, AGROFLOW_DEVICE_ROLE,"
  echo "      AGROFLOW_MQTT_USERNAME, AGROFLOW_MQTT_PASSWORD,"
  echo "      AGROFLOW_SENSOR_*_ID, AGROFLOW_ACTUATOR_ID (si aplica)."
  echo ""
fi

echo "[10/12] Instalando systemd unit..."
sudo cp systemd/agroflow-edge.service /etc/systemd/system/
sudo systemctl daemon-reload

echo "[11/12] (Manual) Editar .env y luego ejecutar:"
echo "        sudo systemctl enable --now agroflow-edge"

echo "[12/12] Verificación rápida (tras enable):"
echo "        sudo systemctl status agroflow-edge"
echo "        sudo journalctl -u agroflow-edge -n 30 --no-pager"
echo "        # En backend: GET /v1/devices/<id> debe mostrar last_seen_at < 2 min."

echo "DONE."
```

### 12.3 Tiempo total esperado

| Paso | Tiempo aprox. |
|---|---|
| `apt update` + `apt upgrade` | 1–2 min |
| `git clone` | 5–10 s |
| `pip install -r requirements.txt` | 1–2 min (paho, pydantic, structlog son livianos; psutil compila wheel en arm64) |
| `apt install python3-picamera2 imx500-tools rpi-imx500-models` | 1–2 min (modelos pesan ~200 MB) |
| Editar `.env` manualmente | 1–2 min |
| `systemctl enable --now` + verificación | 30 s |
| **Total** | **< 5 min en Pi 5 con buena conexión** |

### 12.4 Verificación post-instalación

1. `sudo systemctl status agroflow-edge` → `active (running)`.
2. `sudo journalctl -u agroflow-edge -n 50` → ver línea
   `agroflow_edge_starting role=... fw_version=agroflow-edge/1.0.0` y
   posteriormente `mqtt_connected host=...`.
3. Suscribirse desde el laptop del operador con
   `mosquitto_sub -h mqtt.agroflow.dev -p 8883 --capath /etc/ssl/certs -u <user> -P <pass> -t 'agroflow/<org>/<dev>/heartbeat' -v`.
   Debería llegar un heartbeat cada 60 s.
4. En el backend hacer `GET /v1/devices/<id>` y verificar
   `last_seen_at` actualizado y `status='online'`.

---

## 13. Decisiones a validar con hardware real

Esta sección lista las hipótesis del diseño que solo se confirman al
tener el Pi físico. Cada item incluye **qué se asume**, **cómo se
valida**, **qué hacer si falla**.

### 13.1 Consumo eléctrico bajo carga sostenida

- **Asunción.** La PSU oficial 27 W de la Pi 5 alimenta cómodamente
  CPU + AI Camera haciendo inferencia + DX-LR02 en UART + relé del
  actuador. Idle ~3 W, pico ~10–12 W
  ([`hardware-spec.md`](./hardware-spec.md) §3.3).
- **Cómo se valida.** Con un **USB-C power meter** (e.g. USB power
  delivery analyzer) intercalado entre la PSU y la Pi, ejecutar el
  firmware en modo `multipurpose` con todos los subsistemas activos
  durante 30 min y registrar el consumo medio y el pico.
- **Si falla** (pico sostenido > 20 W o brown-outs registrados en
  `journalctl -k | grep -i "under-voltage"`): cambiar a PSU de 30 W o
  bajar la frecuencia de inferencia.

### 13.2 Throughput de I²C con BME280

- **Asunción.** Una lectura del BME280 por `smbus2` toma < 50 ms y no
  bloquea el event loop de `asyncio` de forma perceptible.
- **Cómo se valida.** Llamar al método `read()` del driver 1000 veces
  en bucle midiendo con `time.perf_counter()`. Calcular p50, p95, p99.
- **Si falla** (p95 > 100 ms): mover la lectura a un
  `asyncio.to_thread()` para no bloquear el loop, o bajar la cadencia
  efectiva.

### 13.3 Latencia y estabilidad del UART con DX-LR02

- **Asunción.** A 115200 baudios la lectura UART del DX-LR02 sostiene
  el throughput LoRa esperado (~1 frame/30 s en SF9/BW125, ~120 B
  útiles) sin pérdida.
- **Cómo se valida.** Con dos DX-LR02 (uno en el Pi gateway, uno en un
  nodo XIAO de prueba), enviar 1000 frames de prueba y contar
  recibidos correctamente parseables por el gateway.
- **Si falla** (pérdida > 5% sin razón radio aparente): bajar baud a
  57600, o usar el pin AUX del DX-LR02 como interrupt para sincronizar
  lectura UART (ver pinout en [`hardware-spec.md`](./hardware-spec.md) §3.5).

### 13.4 Temperatura de CPU bajo carga sostenida con AI Camera

- **Asunción.** El disipador con ventilador activo de la Pi 5 mantiene
  CPU < 75 °C durante 1 h de inferencia continua con MobileNet-SSD a
  30 FPS a 32 °C de ambiente (típico de cuarto técnico tropical).
- **Cómo se valida.** Correr el `vision_agent` real (no stub) durante
  1 h y loguear `cpu_temp` cada 10 s. Inspeccionar el percentil 95 y
  cualquier evento `cpu_temp >= 80 °C` que el firmware del Pi reporta
  con throttling (`vcgencmd get_throttled`).
- **Si falla** (throttle observado o T sostenida > 80 °C): añadir
  active cooling externo (ventilador externo en la caja IP67), o
  reducir FPS a 15.

### 13.5 Estabilidad de WiFi 2.4 GHz en zona rural con interferencia

- **Asunción.** El WiFi interno del Pi 5 en zona rural sostiene
  conexión TCP al broker con < 1% de paquetes perdidos sostenidos.
- **Cómo se valida.** Una vez instalado en la finca real, correr
  durante 24 h el firmware con métricas `net_rx_kbps` y `net_tx_kbps`
  publicadas, y revisar `journalctl` por eventos `mqtt_connect_failed`
  o `on_disconnect`. Criterio de fallo: > 6 desconexiones en 24 h.
- **Si falla**: cambiar a **antena WiFi externa USB** (e.g. dongle
  WiFi USB de alta ganancia), o desplegar un router WiFi exterior en
  la finca que actúe como repetidor, o pasar a Ethernet con cable
  enterrado si es viable.

### 13.6 Volumen de logs con journald

- **Asunción.** El volumen de logs estructurados (heartbeats,
  sensores, warnings) no llena el disco en 30 días en una SD de 32 GB.
- **Cómo se valida.** Estimación previa: 1 línea JSON por evento, ~200
  B, ~30 eventos/min ≈ 9 MB/día ≈ 270 MB/mes. Validar en hardware
  real durante 7 días y extrapolar.
- **Si falla** (crecimiento real > 50 MB/día): configurar
  `/etc/systemd/journald.conf` con `SystemMaxUse=500M`,
  `MaxRetentionSec=30days` y `Storage=persistent`. Recargar
  `systemctl restart systemd-journald`.

### 13.7 Carga del modelo `.rpk` al IMX500

- **Asunción.** El paquete APT `rpi-imx500-models` provee
  `mobilenet-ssd-v2.rpk` directamente cargable por `picamera2` con
  `Picamera2(allocator=...)`, y la carga toma < 10 s en frío.
- **Cómo se valida.** Tiempo medido entre `Picamera2.start()` con
  IMX500 y la primera detección consumible por el agente.
- **Si falla** (modelo no se carga, o > 30 s): documentar el error
  exacto y consultar release notes del paquete; eventualmente
  recompilar el modelo con la toolchain Sony AITRIOS.

---

## 14. Riesgos y trabajo futuro

### 14.1 OTA (Over-The-Air updates)

**Estado V1.** El firmware se actualiza por SSH:

```
sudo -u agroflow git -C /opt/agroflow-edge pull
sudo -u agroflow /opt/agroflow-edge/.venv/bin/pip install -r requirements.txt
sudo systemctl restart agroflow-edge
```

**Trabajo futuro.** Mecanismo OTA gestionado. Opciones:

- **Mender** (Open-source robusto, requiere imagen completa del rootfs).
- **Balena** (sistema completo, lock-in con su nube; aceptable como
  prueba inicial).
- **Sistema propio** basado en tópicos MQTT
  `agroflow/<org>/<dev>/ota/manifest` que apuntan a un release en
  GitHub, con verificación de firma GPG. Es lo más ligero y se
  integra natural en el contrato MQTT existente.

### 14.2 Cifrado de credenciales en disco

**Estado V1.** `.env` está en texto plano con `chmod 600`. Un atacante
con root local ve la password MQTT en claro.

**Trabajo futuro.**

- **`python-keyring`** sobre Secret Service (D-Bus) — funciona en
  Bookworm pero requiere agente gráfico de unlocking; complicado en
  headless.
- **TPM 2.0**. La Pi 5 no tiene TPM dedicado pero soporta TPM externo
  vía SPI. Sellar la password con la PCR del kernel/firmware. Es la
  solución cripto correcta a largo plazo.
- **Mientras tanto.** Aceptamos el riesgo: el `.env` es el secreto, el
  hardening de SSH (key-only, no root) y el firewall son la defensa.

### 14.3 Comandos sobre LoRa (Class-A)

**Estado V1.** No soportado. Cualquier comando hacia un actuador en un
nodo LoRa caduca con TTL 60 min y el backend lo marca `expired` (ver
[`hardware-spec.md`](./hardware-spec.md) §6.4).

**Trabajo futuro.** Implementar la ventana RX corta tras cada TX en el
firmware del nodo XIAO LoRa, y en el bridge LoRa de la Pi el
encolamiento de comandos pendientes para reentregarlos cuando el nodo
abra ventana. Es trabajo conjunto firmware Pi + firmware XIAO.

### 14.4 Múltiples actuadores por Pi

**Estado V1.** El `command_handler` asume **máximo 1 actuador por
Pi** (`AGROFLOW_ACTUATOR_ID`, un solo GPIO). Esto mantiene el
dispatcher trivial.

**Trabajo futuro.** Refactor del `command_handler` para mantener un
diccionario `actuator_id → ActuatorHandle` (con pin GPIO, canal, last
state), y aceptar comandos para cualquiera. Requiere cambio del
schema del `.env` para soportar `AGROFLOW_ACTUATORS_JSON` con un array
de actuadores. El backend ya soporta N actuadores por device (ver
[`models.py`](../src/agroflow/modules/devices/models.py) `Actuator`
con `device_id` FK), así que no requiere cambios server-side.

### 14.5 Detección automática de rotación de credenciales

**Estado V1.** El firmware **no detecta** que el backend rotó sus
credenciales. Si pasa, queda en reconnect loop con
`auth_failure` hasta que el operador actualice el `.env` y reinicie.

**Trabajo futuro.** Watch del archivo `.env` con `inotify`, o un
endpoint REST `GET /v1/devices/{id}/current-credentials` que el Pi
consulte cuando recibe `CONNACK 5` (not authorized). Combinable con
un esquema "dos passwords activas simultáneas durante la ventana de
rotación" en Mosquitto.

### 14.6 Persistencia local de telemetría en outage largo

**Estado V1.** Buffer en memoria FIFO de 1000 entradas. Si el outage
de Internet dura más de ~15 min con sensores a 1/min, se pierden
mensajes.

**Trabajo futuro.** Buffer en SQLite local en
`/opt/agroflow-edge/var/buffer.db` con WAL mode, capacidad ilimitada
(o N horas). Al reconectar, drenar en orden cronológico con throttling
para no saturar al broker. Coste: complejidad + escritura a SD (que
desgasta).

### 14.7 Watchdog hardware

**Estado V1.** No usado. La Pi 5 tiene un watchdog hardware
(`/dev/watchdog`) pero el firmware no lo "pateja". Si el kernel se
cuelga, sólo un reset físico recupera.

**Trabajo futuro.** Habilitar `bcm2835_wdt` y un servicio `watchdog`
(paquete APT) o `systemd`'s native `WatchdogSec=`. Es 10 líneas de
configuración, pero requiere validar que el firmware está sano para
patear el watchdog (no patear si el firmware está congelado en una
operación I/O — escenario sutil).

### 14.8 Múltiples templates de sensores por Pi

**Estado V1.** Los sensores del Pi se enumeran a mano en el `.env`
con UUIDs por código canónico (ver §7.4). Si el template cambia
(añadir un sensor nuevo en el catálogo), el operador debe re-editar
el `.env`.

**Trabajo futuro.** El firmware consulta `GET /v1/devices/{id}` al
arranque y descubre la lista actual de sus sensores. Requiere
endpoint en backend autenticado por las propias credenciales MQTT
(o un JWT específico de device).

---

## Anexo A — Referencias cruzadas rápidas

| Tema | Documento |
|---|---|
| Jerarquía y QoS de tópicos | [`backend-blueprint.md`](./backend-blueprint.md) §9.1, §9.2 |
| Payload exacto de heartbeat | [`data-model-spec.md`](./data-model-spec.md) §7.5 |
| Sensores `system` que publica el Pi | [`data-model-spec.md`](./data-model-spec.md) §7.2 |
| Quality flags (`q`) bitmask | [`data-model-spec.md`](./data-model-spec.md) §7.6 |
| ACLs Mosquitto por device | [`infra/mosquitto/acl`](../infra/mosquitto/acl), [`backend-blueprint.md`](./backend-blueprint.md) §9.4 |
| Modelo `Device` (campos visibles al firmware) | [`src/agroflow/modules/devices/models.py`](../src/agroflow/modules/devices/models.py) |
| Método `claim` y formato de credenciales | [`src/agroflow/modules/devices/provisioning_service.py`](../src/agroflow/modules/devices/provisioning_service.py) (`_mqtt_username_for`, `_generate_mqtt_password`) |
| Trama LoRa binaria (V2) | [`hardware-spec.md`](./hardware-spec.md) §6.3 |
| Contrato de evento de cámara (V2) | [`hardware-spec.md`](./hardware-spec.md) §6.2, [`data-model-spec.md`](./data-model-spec.md) §7.3 |
| Limitación actual de `rotate-credentials` (no sync broker en managed) | [`notas-pre-hardware.md`](../notas-pre-hardware.md) §(a) Día 5 |

---

**Fin del documento.**

Versión: V1 (Día 6, pre-hardware). Próxima revisión: cuando lleguen
los Pi físicos, validar los 7 items de §13 y materializar el código
real en el repo `firmware-pi5`.
