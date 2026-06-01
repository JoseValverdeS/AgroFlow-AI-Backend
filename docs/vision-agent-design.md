# AgroFlow AI — Diseño del agente de visión (`vision_agent`)

> **Estado:** diseño cerrado, sin implementación. Stub vivo en
> [`firmware-pi5-design.md §11.3`](./firmware-pi5-design.md#113-vision_agentpy-stub-v1).
> Este documento es la traducción canónica que el implementador de V2
> debe seguir cuando llegue el hardware AI Camera. No hay decisiones
> abiertas. Cada bloque de pseudocódigo es estructural: nombres de
> funciones, parámetros y orden, no Python ejecutable.
>
> **Fuentes canónicas que este documento referencia y respeta sin
> reinterpretar** (todo cambio sustantivo se eleva como TODO, no se
> resuelve aquí):
>
> - [`hardware-spec.md`](./hardware-spec.md) §3.4, §6.2, §7.4, §8
> - [`data-model-spec.md`](./data-model-spec.md) §7.3, §7.5, §7.6
> - [`backend-blueprint.md`](./backend-blueprint.md) §6.7, §9.1, §9.2, §16.2
> - [`firmware-pi5-design.md`](./firmware-pi5-design.md) §4.3, §4.4, §11.3

---

## Tabla de contenidos

1. [Resumen ejecutivo](#1-resumen-ejecutivo)
2. [Rol en la arquitectura](#2-rol-en-la-arquitectura)
3. [Hardware setup — AI Camera conectada a la Pi 5](#3-hardware-setup--ai-camera-conectada-a-la-pi-5)
4. [Stack Python específico](#4-stack-python-específico)
5. [Modelos disponibles y formato `.rpk`](#5-modelos-disponibles-y-formato-rpk)
6. [Arquitectura interna del `vision_agent`](#6-arquitectura-interna-del-vision_agent)
7. [Política de ventaneo y agregación](#7-política-de-ventaneo-y-agregación)
8. [Upload de imágenes recortadas (opcional)](#8-upload-de-imágenes-recortadas-opcional)
9. [Tópicos MQTT del `vision_agent`](#9-tópicos-mqtt-del-vision_agent)
10. [Performance y consumo](#10-performance-y-consumo)
11. [Métricas Prometheus](#11-métricas-prometheus)
12. [Privacidad y compliance](#12-privacidad-y-compliance)
13. [Decisiones a validar con hardware real](#13-decisiones-a-validar-con-hardware-real)
14. [Riesgos y trabajo futuro](#14-riesgos-y-trabajo-futuro)

---

## 1. Resumen ejecutivo

El `vision_agent` es el subsistema del firmware Pi 5 (descrito en
[`firmware-pi5-design.md`](./firmware-pi5-design.md)) que **captura
frames con la Raspberry Pi AI Camera (sensor Sony IMX500), ejecuta
inferencia dentro del propio sensor, y publica eventos estructurados
al broker MQTT**. Corre en una Pi 5 cuyo `Device.role` es `camera` o
`multipurpose` ([`firmware-pi5-design.md §4.4`](./firmware-pi5-design.md#44-modo-selector))
y se activa cuando `AGROFLOW_VISION_ENABLED=true` y la cámara está
conectada por MIPI CSI (Anexo A de `hardware-spec.md`).

Su responsabilidad única es **traducir tensores de salida del IMX500
en eventos JSON** que cumplen el contrato canónico del backend
([`data-model-spec.md §7.3`](./data-model-spec.md#73-raspberry-pi-ai-camera-imx500))
y empujarlos al broker. Lo que el agente **no** hace, por contrato
explícito ([`hardware-spec.md §3.4`](./hardware-spec.md#34-raspberry-pi-ai-camera-sony-imx500)
y [`data-model-spec.md §7.3`](./data-model-spec.md#73-raspberry-pi-ai-camera-imx500)):

- **No transmite frames crudos por MQTT.** Ni siquiera comprimidos.
  Si hace falta evidencia visual, se sube una **imagen recortada del
  bbox** por HTTP al endpoint `POST /v1/media/assets` y sólo viaja la
  referencia (`img_ref`).
- **No hace post-procesado pesado en la CPU del Pi.** Toda la
  inferencia ocurre dentro del NPU del IMX500; el Pi recibe ya los
  tensores filtrados y los traduce a JSON.
- **No almacena vídeo persistente.** No hay buffer rotativo, no hay
  grabación local. Las imágenes opcionales se suben al backend y la
  responsabilidad del lifecycle (retención, borrado, S3) es del
  módulo `media` ([`backend-blueprint.md §6.7`](./backend-blueprint.md#67-media-v1)).
- **No emite tensores brutos** ni JPEGs base64 dentro del payload
  MQTT (prohibido por el JSON Schema del sensor `vision_event`,
  [`data-model-spec.md §7.3`](./data-model-spec.md#73-raspberry-pi-ai-camera-imx500)).
- **No supera 32 detecciones por evento.** Si la ventana acumula
  más, el agente **debe** truncar (top-N por score).

---

## 2. Rol en la arquitectura

```
┌─────────────── Raspberry Pi AI Camera ───────────────┐
│                                                       │
│  Sony IMX500   ┌──────────┐                          │
│  (12 MP CMOS)  │ NPU      │  modelo .rpk preloadado  │
│                │ on-chip  │  (MobileNet-SSD por      │
│                │          │   defecto)               │
│                └────┬─────┘                          │
│                     │ tensores de salida             │
│                     │ (bboxes, classes, scores)      │
│  RP2040 front-end MIPI                                │
└─────────────────────┼────────────────────────────────┘
                      │ MIPI CSI 22-pin FFC
                      ▼
┌─────────────────────── Raspberry Pi 5 ───────────────┐
│                                                       │
│   ┌──────── agroflow-edge.service (asyncio) ──────┐  │
│   │                                                 │  │
│   │   main.py ── crea task vision_agent_loop() ◄──┼── §4.4 firmware
│   │       │                                         │  │
│   │       ▼                                         │  │
│   │   ┌─────────── vision_agent ─────────────┐    │  │
│   │   │  Picamera2(imx500_model=...)          │    │  │
│   │   │  loop:                                │    │  │
│   │   │    capture_request()                  │    │  │
│   │   │    parse_outputs()                    │    │  │
│   │   │    accumulate_in_window()             │    │  │
│   │   │    if score≥threshold: upload_img()   │    │  │
│   │   │    on window close: publish event     │    │  │
│   │   └────────────────┬──────────────────────┘    │  │
│   │                    │ MqttClient.publish_json()   │  │
│   │                    │ httpx.post("/v1/media/...")  │  │
│   └────────────────────┼─────────────────────────────┘  │
└────────────────────────┼─────────────────────────────┘
                         │ TLS MQTT 8883  +  HTTPS REST
                         ▼
                Mosquitto del backend
                Backend FastAPI (módulo media)
```

**Decisión de arranque (no es un binario aparte).** Como con el
`lora_bridge` ([`lora-bridge-design.md §2`](./lora-bridge-design.md#2-rol-en-la-arquitectura)),
el `vision_agent` se distribuye como **task `asyncio`** dentro del
proceso `agroflow-edge.service`, no como systemd separado. Razones
idénticas: un solo unit, comparte `MqttClient`, comparte logging y
métricas. El switching ya está cableado en `main.py`
([`firmware-pi5-design.md §9.1`](./firmware-pi5-design.md#91-mainpy)):
cuando `device_role == "camera"` o
`(device_role == "multipurpose" and vision_enabled)`, `main.py`
añade `vision_agent_loop(mqtt, config)` al `asyncio.gather(...)`.

---

## 3. Hardware setup — AI Camera conectada a la Pi 5

### 3.1 Cableado físico (idem [`hardware-spec.md` Anexo A](./hardware-spec.md#anexo-a--cheat-sheet-de-conexionado))

```
Pi 5  CSI/MIPI connector (dedicado)
                  │
                  │ FFC 22-pin, lado azul hacia el conector USB del Pi
                  │
                  ▼
            AI Camera (IMX500)
```

Notas operativas:

- **Cable corto que viene con la cámara: 15 cm.** Suficiente si la
  cámara se monta junto al Pi en la misma caja. Si la cámara va lejos
  (caja de electrónica separada de la caja de la cámara), **comprar
  cable FFC 22-pin de 30 cm o 50 cm aparte** — el largo máximo
  confiable a MIPI CSI sin shield es ~50 cm.
- **Orientación.** El lado **azul** del cable plano va hacia el
  conector USB del Pi 5; los **pines plateados** miran hacia el
  conector. Insertar al revés no daña el hardware (los contactos no
  hacen contacto correcto), pero la cámara no será detectada por
  `libcamera-hello`.
- La Pi 5 tiene **dos conectores CSI** (CAM0 y CAM1). Cualquiera
  funciona; el firmware no asume cuál. Si se conecta a CAM1,
  posiblemente hay que ajustar `libcamera` config (validar §13).

### 3.2 Habilitar interfaz CSI en el OS

Una sola vez por Pi recién flasheada:

```
sudo raspi-config nonint do_camera 0     # 0 = enable
sudo reboot
```

(Equivalente al menú `sudo raspi-config` → `Interfaces` → `Camera` →
`enable`.) Esta acción ya está cubierta en el bootstrap de OS
descrito en [`firmware-pi5-design.md §2`](./firmware-pi5-design.md#2-setup-del-sistema-operativo).

### 3.3 Paquetes del sistema (vía APT, **no** pip)

Los paquetes para la AI Camera vienen del repo oficial de Raspberry
Pi y **no se instalan con pip**. Esta restricción es importante:
`pip install picamera2` no incluye los bindings nativos del IMX500.

```
sudo apt update
sudo apt install -y \
  python3-picamera2 \
  imx500-tools \
  imx500-all
```

Lo que aporta cada paquete:

| Paquete | Aporta |
|---|---|
| `python3-picamera2` | API Python de alto nivel sobre `libcamera` con bindings para IMX500. |
| `imx500-tools` | Utilidades CLI para cargar firmware al sensor y compilar modelos (`imx500-package` + `imx500-rpk-validate`). |
| `imx500-all` | Modelos de referencia precompilados (`.rpk`): MobileNet-V2, SSD MobileNet, EfficientDet-lite0, PoseNet, YOLOv8n. Pesan ~200 MB en `/usr/share/imx500-models/`. |

> **Nota.** En [`firmware-pi5-design.md §11.3`](./firmware-pi5-design.md#113-vision_agentpy-stub-v1)
> el paquete `imx500-all` aparece referenciado como `rpi-imx500-models`.
> Ambos nombres se han usado en distintas releases del repo APT de
> Raspberry Pi OS Bookworm; el implementador debe verificar el nombre
> exacto vigente con `apt search imx500` antes de hardcodearlo en
> `install.sh`.

### 3.4 Verificación post-instalación

```
libcamera-hello --list-cameras
# Esperado: una línea para la "IMX500" con su /dev y modos disponibles.

ls /usr/share/imx500-models/
# Esperado: varios archivos .rpk, incluyendo
# imx500_network_ssd_mobilenetv2_fpnlite_320x320_pp.rpk

python3 -c "from picamera2 import Picamera2; print(Picamera2.global_camera_info())"
# Esperado: una lista no vacía con un dict que incluya "Model": "imx500"
```

Si `libcamera-hello` no la lista, comprobar: cable bien insertado
(reiniciar tras reinsertar), interfaz CSI habilitada en raspi-config,
voltaje del Pi (un Pi con under-voltage no inicializa CSI), reboot
completo (no sólo logout).

### 3.5 Configuración runtime relevante

El agente lee los siguientes valores del `.env` (consistente con el
esquema de [`firmware-pi5-design.md §7.4`](./firmware-pi5-design.md#74-esquema-del-env);
estas tres entradas se añaden al `.env.example` en V2):

```ini
# Modelo .rpk activo (path absoluto). Cambiar requiere systemctl restart.
AGROFLOW_VISION_MODEL=/usr/share/imx500-models/imx500_network_ssd_mobilenetv2_fpnlite_320x320_pp.rpk

# Umbral mínimo de score para considerar una detección.
AGROFLOW_VISION_THRESHOLD=0.55

# Ventana de agregación (segundos). Una publicación MQTT por ventana.
AGROFLOW_VISION_WINDOW_S=10

# Umbral de score por encima del cual se sube imagen recortada.
AGROFLOW_VISION_UPLOAD_THRESHOLD=0.85

# UUID del sensor lógico vision_event de esta Pi (viene del claim).
AGROFLOW_SENSOR_VISION_EVENT_ID=...
```

`AGROFLOW_SENSOR_VISION_EVENT_ID` ya está reservado en
[`firmware-pi5-design.md §7.4`](./firmware-pi5-design.md#74-esquema-del-env)
como entrada opcional ("si AI Camera presente"). Cambio de modelo →
`systemctl restart agroflow-edge`. OTA de modelos `.rpk` es trabajo
futuro (§14).

---

## 4. Stack Python específico

Sobre lo ya presente en el firmware base
([`firmware-pi5-design.md §3`](./firmware-pi5-design.md#3-stack-python-y-dependencias)),
el agente añade:

| Componente | Origen | Por qué |
|---|---|---|
| `picamera2` | APT (`python3-picamera2`) | API oficial sobre `libcamera` con soporte explícito para IMX500. La versión PyPI **no** incluye los bindings nativos del NPU. |
| `imx500-tools` | APT | Helpers `Imx500` que vienen con `picamera2` para parsear tensores específicos del modelo cargado. |
| `httpx` | ya presente en el firmware base (síncrono y async) | Subida HTTPS de las imágenes recortadas a `POST /v1/media/assets`. No introducir `requests` para no duplicar dependencias. |
| `Pillow` (`python3-pil` por APT, no pip) | APT | Cropping del bbox + JPEG encoding. Pillow desde APT viene optimizado con libjpeg-turbo en Bookworm — más rápido y menos RAM que la wheel de pip. |

Explícitamente **descartado** en V1/V2:

- **`opencv-python`.** Pesa ~200 MB, demanda compilación nativa y
  toda su utilidad (filtros, transformaciones, decodificación) la
  cubre Pillow para nuestro caso (cropping + JPEG). Si en V3 hay
  necesidad real (post-procesado de tensores fuera del IMX500), se
  reevalúa.
- **`numpy` directo en hot path.** Aunque viene como dependencia
  transitiva de `picamera2`, no se usa para cómputo del agente:
  todas las operaciones que harían falta en numpy ya las hace el NPU.
- **`tensorflow` / `tflite-runtime`.** El modelo corre en el sensor,
  no en el Pi. Cargar TF en el proceso del firmware multiplicaría la
  huella de RAM por 5×.

> El virtualenv del firmware se crea con `--system-site-packages`
> ([`firmware-pi5-design.md §12.2`](./firmware-pi5-design.md#122-script-installsh-pseudocódigo))
> precisamente para que `picamera2`, instalado por APT a nivel sistema,
> sea importable desde el código del agente sin re-instalar nada vía
> pip.

---

## 5. Modelos disponibles y formato `.rpk`

El IMX500 **no ejecuta TensorFlow Lite ni ONNX directamente**. Los
modelos vienen en formato propietario `.rpk` (Raspberry Pi Kit / Sony
AITRIOS), que es el resultado de pasar un modelo TF/ONNX por la
toolchain de compilación de Sony AITRIOS.

### 5.1 Modelos precompilados oficiales

Tras `sudo apt install imx500-all` (ver §3.3), los siguientes
modelos están en `/usr/share/imx500-models/`:

| Modelo `.rpk` | Caso de uso | FPS típico | Notas |
|---|---|---|---|
| `imx500_network_mobilenet_v2.rpk` | Clasificación genérica de objetos (1000 clases ImageNet) | 30+ | Devuelve top-K classes por frame. No es detector. |
| `imx500_network_ssd_mobilenetv2_fpnlite_320x320_pp.rpk` | Detección de objetos COCO (80 clases: person, car, dog, bottle, ...) | ~30 | **Recomendado para MVP AgroFlow.** Detecta personas, vehículos, animales útiles para vigilancia básica del predio. |
| `imx500_network_efficientdet_lite0_pp.rpk` | Detección más precisa | 15–20 | Mejor mAP que SSD pero menos FPS. Útil si se observan falsos positivos persistentes con SSD. |
| `imx500_network_posenet.rpk` | Pose estimation (esqueleto humano) | 30 | Útil futuro para detectar trabajadores caídos / posturas inseguras. No prioridad MVP. |
| `imx500_network_yolov8n_pp.rpk` | YOLOv8 nano (COCO + variantes) | 25–30 | Alternativa moderna a SSD; el SDK de Picamera2 trae helper para parsear sus outputs. |

### 5.2 Decisión para AgroFlow MVP

**Empezar con SSD MobileNet** (`imx500_network_ssd_mobilenetv2_fpnlite_320x320_pp.rpk`).
Razones:

- Cubre el caso de uso más obvio: "decirme si pasa una persona o
  vehículo por la cámara" → vigilancia del predio.
- El SDK de Picamera2 trae helper para parsear sus outputs sin
  escribir parser custom.
- 30 FPS holgados con CPU < 5 % en el Pi.
- 80 clases es ruidoso para agro (detecta "horse", "cow", "sheep",
  "dog", "bird" útiles; y "fire hydrant", "stop sign", "skateboard"
  irrelevantes que se filtran por una whitelist en config —
  trabajo futuro).

**Modelos custom para plagas / fenología son V2+:**
requieren dataset etiquetado + paso por **AITRIOS de Sony** para
compilar a `.rpk`. AITRIOS es un servicio cloud + toolchain local que
acepta modelos en SavedModel/ONNX y emite el `.rpk` quantizado para
el NPU del IMX500. El roadmap del backend AgroFlow no contempla este
flujo todavía.

### 5.3 Path del modelo activo

La ruta vive en `.env` (§3.5). Cambio de modelo es operacional:

```
# (1) Editar /opt/agroflow-edge/.env
AGROFLOW_VISION_MODEL=/usr/share/imx500-models/imx500_network_efficientdet_lite0_pp.rpk

# (2) Reiniciar el servicio
sudo systemctl restart agroflow-edge

# (3) Verificar carga del modelo en los logs
sudo journalctl -u agroflow-edge -f
# Esperado en INFO: vision_camera_started model=...
```

**OTA de modelos `.rpk`** (push remoto desde el backend) es trabajo
futuro (§14): mismo mecanismo de OTA pendiente para firmware
([`hardware-spec.md §9`](./hardware-spec.md#9-operación-observabilidad-y-mantenimiento)).

---

## 6. Arquitectura interna del `vision_agent`

### 6.1 Flujo principal (pseudocódigo)

> **Importante:** lo que sigue **no es código Python ejecutable**. Es
> estructural: nombres de funciones, parámetros, orden. Mismo estilo
> que [`firmware-pi5-design.md §9`](./firmware-pi5-design.md#9-pseudocódigo-del-flujo-principal).

```
async def vision_agent_loop(mqtt, config):
    log = get_logger("vision_agent")

    // 1. Init cámara con modelo IMX500
    picam2 = Picamera2(imx500_model=config.vision_model_path)
    cam_config = picam2.create_preview_configuration(
        main={"size": (640, 480), "format": "RGB888"}
    )
    picam2.configure(cam_config)
    picam2.start()
    log.info("vision_camera_started",
             model=basename(config.vision_model_path),
             threshold=config.vision_threshold,
             window_s=config.vision_window_s)

    // 2. State de la ventana de agregación
    window_detections = []           // lista de Detection objects
    window_start_ts   = now_unix()
    api_client = BackendClient.from_config(config)
                                     // mismo que usa el firmware base

    // 3. Tópico fijo: el sensor_id del vision_event vive en config
    topic = build_reading_topic(
        org=config.org_id,
        field=config.field_id,
        zone=config.zone_id,
        sensor=config.sensor_vision_event_id,
    )
    // p.ej. "agroflow/<org>/<field>/<zone>/<sensor>/reading"

    // 4. Loop principal
    while True:
        // (a) Captura + inferencia in-sensor (~33 ms para 30 FPS)
        request = picam2.capture_request()
        try:
            metadata    = request.get_metadata()
            outputs     = metadata.get("Imx500.Output")  // tensores raw
            duration_ms = metadata.get("FrameDuration")
                          # cast a int millisecond si viene en us

            if outputs is not None:
                detections = parse_ssd_outputs(
                    outputs,
                    score_threshold=config.vision_threshold,
                )
                if detections:
                    window_detections.extend(detections)
                    metrics.vision_detections_total.inc(
                        n=len(detections), labels_per_class=True
                    )

                    // (b) ¿Algún score muy alto? Subir imagen recortada
                    for det in detections:
                        if det.score >= config.vision_upload_threshold:
                            img_array = request.make_array("main")
                            try:
                                det.img_ref = await upload_cropped_image(
                                    img_array, det.bbox, det,
                                    api_client, config,
                                )
                            except UploadError as e:
                                log.warning("vision_upload_failed",
                                            error=str(e))
                                # No bloquear el evento por una imagen.
                                det.img_ref = None
        finally:
            request.release()
            // Liberar buffer; obligatorio para no fugar memoria.

        // (c) ¿Cerrar ventana?
        if (now_unix() - window_start_ts) >= config.vision_window_s:
            if window_detections:
                payload = build_vision_event_payload(
                    detections=window_detections,
                    model=basename(config.vision_model_path),
                    model_rev=config.vision_model_rev,    // p.ej. "imx500-2024.10"
                    duration_ms=duration_ms,
                    frame_id=None,                         // ver §6.3
                    window_start=window_start_ts,
                    window_end=now_unix(),
                )
                try:
                    await mqtt.publish_json(
                        topic=topic,
                        payload=payload,
                        qos=0,
                        retain=False,
                    )
                    metrics.vision_events_published_total.inc()
                    log.info("vision_event_published",
                             n=len(payload["vj"]["detections"]),
                             window_s=config.vision_window_s)
                except MqttPublishError as e:
                    log.warning("vision_event_publish_failed", error=str(e))
                    metrics.vision_events_publish_errors_total.inc()
            window_detections = []
            window_start_ts   = now_unix()

        // (d) Ceder control al event loop (no bloquear heartbeat ni MQTT in)
        await asyncio.sleep(0)
```

### 6.2 `parse_ssd_outputs(outputs, score_threshold)`

Recibe el output raw del IMX500 (formato específico del modelo). Para
SSD MobileNet, son **3 tensores**: `boxes` (Nx4 floats normalizados
0–1), `classes` (N ints — índice COCO), `scores` (N floats 0–1). El
helper `picamera2.imx500.Imx500.parse_detections(...)` ya devuelve
una lista de objetos `(category, score, box)` con las coordenadas
denormalizadas al tamaño del frame. Esta función envuelve eso,
aplica el `score_threshold`, mapea `category` (índice numérico) a
nombre legible (`'person'`, `'car'`, etc.) vía la tabla COCO oficial
distribuida en `imx500-all`, y devuelve una lista de objetos
`Detection`:

```
@dataclass
class Detection:
    class_name: str           # p.ej. "person"
    score:      float         # 0.0–1.0
    bbox:       tuple[int, int, int, int]   # (x, y, w, h) px en frame 640x480
    track_id:   str | None    # None en V1; ver §7.2
    img_ref:    str | None    # set por upload_cropped_image si aplica
```

### 6.3 `build_vision_event_payload(...)`

Construye el dict exacto del contrato canónico
([`data-model-spec.md §7.3`](./data-model-spec.md#73-raspberry-pi-ai-camera-imx500)):

```
{
  "ts": <window_end>,
  "vj": {
    "model":       "<basename del .rpk>",
    "model_rev":   "<de config; p.ej. 'imx500-2024.10'>",
    "duration_ms": <último FrameDuration medido, o promedio de la ventana>,
    "detections": [
      {
        "class": "<class_name>",
        "score": <float redondeado a 4 decimales>,
        "bbox":  [x, y, w, h],
        "track_id": "<si aplica; omitir en V1>",
        "img_ref":  "<si aplica; omitir si None>"
      },
      ...
    ],
    "frame_id": <int; opcional, contador local del agente>,
    "img_ref":  "<global de la ventana si UNA sola imagen representa todo el evento; en V1 va por-detección, este campo se omite>"
  },
  "q": 0
}
```

Sobre `frame_id`: el `metadata.SensorTimestamp` del IMX500 da un
timestamp del sensor, pero **no** un contador de frame estable entre
boots. El agente mantiene un contador local en RAM
(`self._frame_counter`) que arranca en 0 al boot y se incrementa por
cada `capture_request` exitoso. Sirve para correlacionar la imagen
subida con el evento (en V1, opcional).

### 6.4 `upload_cropped_image(img_array, bbox, det, api_client, config)`

Bloque corto del flujo:

1. Recortar el bbox + 10 % de padding (limitado a los bordes del
   frame).
2. Codificar como JPEG calidad 85 (balance peso/calidad).
3. `POST /v1/media/assets` multipart con campos:
   - `file`: bytes del JPEG.
   - `metadata`: JSON con `{org_id, zone_id, sensor_id,
     detection_class, score, ts}` para que el backend lo indexe.
4. Backend devuelve `{ asset_id, ref }` (formato
   `"media/2026/05/23/cam01-<seq>.jpg"`, alineado con el ejemplo de
   [`hardware-spec.md §6.2`](./hardware-spec.md#62-raspberry-pi-ai-camera--evento-de-inferencia)).
5. Devolver `ref` para que se incluya en el payload.

**Importante:** si el upload falla (backend caído, sin Internet,
timeout, 413 Payload Too Large), el agente:

- **Publica el `vision_event` SIN `img_ref`** (es opcional por
  contrato).
- Loguea con `warning`.
- Cuenta `vision_image_upload_errors_total`.
- **No bloquea** la cola de eventos por una imagen perdida — la
  pérdida de evidencia visual es menos grave que la pérdida de la
  detección en sí.

### 6.5 `BackendClient`

Wrapper httpx ya disponible en el firmware base (lo usa también el
`lora_bridge` en su flujo de claim cache,
[`lora-bridge-design.md §5`](./lora-bridge-design.md#5-cache-local-de-mapeo-sqlite)).
Reutilizar; no crear cliente HTTP propio.

---

## 7. Política de ventaneo y agregación

### 7.1 Por qué no se publica cada detección individualmente

A 30 FPS con detección continua de una sola persona en frame, el
agente generaría **30 eventos/segundo**, **108 000 eventos/hora** por
cámara. Esto:

- Satura MQTT (volumen mucho mayor que los sensores ambientales —
  alteraría el dimensionado del subscriber y de TimescaleDB).
- Llena la hypertable `telemetry_readings` con ruido prácticamente
  redundante (la misma persona vista 300 veces seguidas).
- Hace inútil la UI de revisión de eventos (no se puede revisar 100K
  detecciones/h por cámara).

### 7.2 Estrategia: ventana fija + truncamiento por score

**Ventana fija de N segundos** (default 10 s, configurable por
`AGROFLOW_VISION_WINDOW_S`). Dentro de la ventana, todas las
detecciones se acumulan. Al cerrar la ventana, se publica **un único
mensaje MQTT** con todas las detecciones agrupadas (hasta 32 por el
límite del JSON Schema).

Variantes contempladas:

- Ventana 5 s: mayor frescura, más mensajes.
- Ventana 10 s (default): balance.
- Ventana 30 s: menos mensajes, latencia inaceptable para
  vigilancia.
- Ventana adaptativa (V2): si hay detecciones, ventana corta; si no,
  ventana larga (digest). Trabajo futuro.

### 7.3 Reglas de truncamiento (>32 detections)

Si `len(window_detections) > 32`:

1. Ordenar por `score DESC`.
2. Tomar las **top 32**.
3. Loguear cuántas se descartaron (`info`, no `warning` — esperable).
4. Métrica `vision_detections_truncated_total`.

```
def truncate_detections(dets, max_n=32):
    if len(dets) <= max_n:
        return dets, 0
    dets_sorted = sorted(dets, key=lambda d: d.score, reverse=True)
    truncated   = len(dets) - max_n
    return dets_sorted[:max_n], truncated
```

### 7.4 Reglas de deduplicación opcional (V2)

Si en V2 se integra un modelo con **tracking** (YOLOv8 + SORT, por
ejemplo), el agente puede agrupar detecciones del mismo `track_id` y
publicar **sólo la última** del track dentro de la ventana. Esto
reduce el ruido de "una persona vista 300 frames seguidos = 300
eventos" a "un track de persona = 1 evento".

**V1 no implementa tracking.** El campo `track_id` se omite (es
opcional en el schema). V2 lo activa cuando se cambie el modelo a uno
con tracker.

### 7.5 Ventanas vacías

Si una ventana cierra **sin detecciones** (`window_detections == []`),
**no se publica nada**. La ausencia de eventos es la situación normal
y no aporta señal al backend. El heartbeat del Pi
([`firmware-pi5-design.md §9.3`](./firmware-pi5-design.md#93-heartbeat_loop))
ya confirma que la cámara sigue viva.

Excepción para V2 (no V1): **digest cada 60 s** (estilo
[`hardware-spec.md §6.2`](./hardware-spec.md#62-raspberry-pi-ai-camera--evento-de-inferencia))
con `detections: []` y `vj.window_summary: {frames_processed:
N, frames_with_detections: M}` para confirmar al backend que la
cámara está procesando, no sólo viva. Esto **no se implementa en V1**
para no inflar TimescaleDB con eventos vacíos.

---

## 8. Upload de imágenes recortadas (opcional)

### 8.1 Cuándo se sube

Sólo cuando el `score` de una detección supera
`AGROFLOW_VISION_UPLOAD_THRESHOLD` (default **0.85**). Esto evita
inundar el storage con imágenes irrelevantes — sólo se conservan las
detecciones de las que se está seguro.

Si **ninguna** detección de una ventana supera el umbral, no se sube
nada y todas las `img_ref` del payload se omiten.

### 8.2 Flujo detallado

```
async def upload_cropped_image(img_array, bbox, det, api_client, config):
    // 1. Recortar bbox con 10% padding
    x, y, w, h = bbox
    pad_x = int(w * 0.10)
    pad_y = int(h * 0.10)
    crop_box = (
        max(0,                x - pad_x),
        max(0,                y - pad_y),
        min(img_array.shape[1], x + w + pad_x),
        min(img_array.shape[0], y + h + pad_y),
    )
    cropped = Image.fromarray(img_array).crop(crop_box)

    // 2. Encode JPEG quality 85
    buf = io.BytesIO()
    cropped.save(buf, format="JPEG", quality=85, optimize=True)
    jpeg_bytes = buf.getvalue()

    // 3. POST multipart al backend
    metadata = {
        "org_id":          config.org_id,
        "zone_id":         config.zone_id,
        "sensor_id":       config.sensor_vision_event_id,
        "detection_class": det.class_name,
        "score":           round(det.score, 4),
        "ts":              now_unix(),
    }
    resp = await api_client.post(
        "/v1/media/assets",
        files={
            "file":     ("crop.jpg", jpeg_bytes, "image/jpeg"),
            "metadata": (None, json.dumps(metadata), "application/json"),
        },
        timeout_s=10,
    )
    resp.raise_for_status()
    return resp.json()["ref"]
    // p.ej. "media/2026/05/23/cam01-NNN.jpg"
```

### 8.3 Errores tolerados sin tirar la cola

| Error | Reacción |
|---|---|
| `httpx.ConnectError` (backend caído) | Log `warning`, métrica, devolver `None`, publicar evento sin `img_ref`. |
| `httpx.ReadTimeout` (backend lento) | Idem. |
| HTTP 413 Payload Too Large | Log `warning` con tamaño del JPEG; reducir quality a 70 y reintentar UNA vez; si vuelve a fallar, abandonar. |
| HTTP 401/403 | Log `error` (probablemente credenciales mal); no reintentar; el firmware base ya intentará renovar el JWT al siguiente request. |
| HTTP 5xx | Log `warning`; un solo reintento con backoff 1 s; si vuelve a fallar, abandonar. |

### 8.4 Storage del backend

El backend gestiona el lifecycle de las imágenes en el módulo
`media` ([`backend-blueprint.md §6.7`](./backend-blueprint.md#67-media-v1)).
En V1 está marcado como "no se implementa"; cuando se implemente:

- Filesystem local en `var/media/` para desarrollo.
- S3 (o equivalente compatible) en producción, con cifrado at-rest.
- Retención **30 días** máxima (política de §12).
- Borrado en cascada al soft-delete de la organización.

> **TODO backend** (no implementar aquí). Endpoint
> `POST /v1/media/assets` con multipart `file + metadata`. El agente
> de visión es uno de sus consumidores; otros (UI de adjunto manual
> de fotos a una zona) también lo usarán.

---

## 9. Tópicos MQTT del `vision_agent`

Idem al contrato canónico ([`backend-blueprint.md §9.1`](./backend-blueprint.md#91-jerarquía-de-topics)
y [`hardware-spec.md §6.2`](./hardware-spec.md#62-raspberry-pi-ai-camera--evento-de-inferencia)).

### 9.1 Publish

```
agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading

  QoS:     0
  Retain:  no
  Cadencia: cada AGROFLOW_VISION_WINDOW_S segundos (default 10 s),
            sólo si hubo ≥1 detección en la ventana
  Payload:
    {
      "ts": <window_end epoch s>,
      "vj": {
        "model":       "...",
        "model_rev":   "...",
        "duration_ms": <int 0..60000>,
        "detections":  [ ... ],          # max 32, validado por backend
        "frame_id":    <int>,
        "img_ref":     "..."             # opcional
      },
      "q": 0
    }
```

`<sensorId>` viene de `AGROFLOW_SENSOR_VISION_EVENT_ID` (§3.5), que
a su vez vino del claim del device con plantilla `pi5-ai-camera`. El
`sensor_blueprint` de esa plantilla crea automáticamente un sensor de
tipo `vision_event`
([`data-model-spec.md §7.3`](./data-model-spec.md#73-raspberry-pi-ai-camera-imx500)).

### 9.2 Subscribe (ninguno en V1)

**El `vision_agent` no se suscribe a comandos.** La cámara no
acciona nada físicamente: no enfoca, no zoom, no recorre. Si en V2 se
añade una funcionalidad como "snapshot bajo demanda" (HTTP push), se
escuchará en un tópico `agroflow/<orgId>/<deviceId>/camera/command`
con QoS 1, formato consistente con el actuator command de
[`backend-blueprint.md §9.3`](./backend-blueprint.md#93-payloads-json-mínimo).
**No implementar en V1.**

### 9.3 Heartbeat (delegado)

El heartbeat del Pi 5 ya se publica en
`agroflow/<orgId>/<deviceId>/heartbeat` por
[`firmware-pi5-design.md §9.3`](./firmware-pi5-design.md#93-heartbeat_loop).
El `vision_agent` **no** publica un heartbeat propio — la cámara
hereda el del Pi (consistente con
[`data-model-spec.md §7.5`](./data-model-spec.md#75-heartbeats-y-telemetría-de-salud-todos)
que dice "Camera (siempre vía Pi) | hereda de la Pi").

---

## 10. Performance y consumo

Basado en datasheet IMX500 y RPi 5
([`hardware-spec.md §3.3`, `§3.4`](./hardware-spec.md#33-raspberry-pi-5)).
Estos son **valores esperados, no medidos** — la validación real
queda en §13.

| Métrica | Valor esperado |
|---|---|
| CPU del Pi durante inferencia | **< 5 %** (el modelo corre en el NPU del IMX500, no en CPU). El proceso del agente sólo recibe tensores y los serializa. |
| RAM del proceso del agente | ~50–80 MB residente (Pillow + buffers de Picamera2). |
| FPS típico con SSD MobileNet 320×320 | ~30 FPS (limitado por el sensor, no por el NPU). |
| Latencia de inferencia (in-sensor) | ~33 ms por frame (`1 / FPS`). |
| Consumo Pi 5 con cámara activa + agente | ~6–8 W (vs ~3 W idle). Confirma la necesidad de PSU oficial 27 W ([`firmware-pi5-design.md §13.1`](./firmware-pi5-design.md#131-consumo-eléctrico-bajo-carga-sostenida)). |
| Temperatura sostenida | 65–75 °C con disipador con ventilador; sin ventilador puede thermal-throttle al sostener inferencia continua. |
| Bandwidth MQTT (con detección continua) | < 5 KB/s incluso publicando una ventana de 32 detecciones cada 10 s (el payload comprime bien). |
| Bandwidth HTTPS (upload de imágenes) | Variable — depende de cuántas detecciones cruzan `upload_threshold`. A 1 imagen/min × 50 KB = ~50 KB/min = ~70 MB/día. |

### 10.1 Cuellos de botella esperados y mitigación

Si los logs muestran `frame_drop_rate > 10 %` o
`inference_latency_p99 > 100 ms`, hay un cuello de botella **no en el
NPU** (que es determinístico), sino en:

1. **CPU del Pi consumida por otro proceso** → revisar `top`,
   probablemente `lora_bridge` con backpressure, o un crash loop de
   otro servicio.
2. **`capture_request()` bloqueado por Pillow encoding** → la
   codificación JPEG ocurre síncrona dentro del loop. Si una
   detección con score alto requiere upload pero el bucle de captura
   ya tiene el siguiente frame listo, hay contención. Mitigación:
   mover `upload_cropped_image` a un `asyncio.create_task` (fire and
   forget) con un `asyncio.Semaphore(2)` que limite uploads
   concurrentes.
3. **Modelo demasiado grande para el NPU** → cambiar a un modelo más
   ligero (mobilenet_v2 → ssd_mobilenetv2 ya está; volver atrás
   sólo si SSD da problemas en una unidad concreta).

---

## 11. Métricas Prometheus

Mismas reglas que las del `lora_bridge`
([`lora-bridge-design.md §10`](./lora-bridge-design.md#10-métricas-prometheus-a-exponer)):
registrar en el `registry` global del firmware, exponer por
`/metrics` (alineado con
[`backend-blueprint.md §16.2`](./backend-blueprint.md#162-métricas)).

| Métrica | Tipo | Labels | Descripción |
|---|---|---|---|
| `vision_frames_processed_total` | counter | — | Frames capturados y parseados. |
| `vision_frames_drop_total` | counter | `reason` ∈ {`no_outputs`, `capture_error`} | Frames sin tensores o con error de captura. |
| `vision_detections_total` | counter | `class` (label dinámico: person, vehicle, ...) | Detecciones individuales emitidas por el NPU. |
| `vision_detections_truncated_total` | counter | — | Veces que una ventana superó 32 detections y se truncó (§7.3). |
| `vision_events_published_total` | counter | — | Eventos MQTT publicados. |
| `vision_events_publish_errors_total` | counter | — | Fallos al publicar al broker. |
| `vision_images_uploaded_total` | counter | `class` | Imágenes subidas exitosamente. |
| `vision_image_upload_errors_total` | counter | `reason` ∈ {`connect`, `timeout`, `413`, `4xx`, `5xx`} | Fallos de upload. |
| `vision_inference_latency_seconds` | histogram (buckets 0.005, 0.01, 0.02, 0.05, 0.1, 0.5) | — | `duration_ms` del metadata, en segundos. |
| `vision_camera_disconnected_total` | counter | — | Reconexiones forzadas tras `capture_request` que lanza excepción de hardware. |
| `vision_window_size_avg` | gauge | — | Promedio de detecciones por ventana publicada (no por ventana procesada — las vacías no cuentan). |

### 11.1 Alertas derivadas (operacional, no implementadas aquí)

Estas se documentan como sugerencias para el monitoring del backend:

- `rate(vision_frames_processed_total[1m]) < 10` durante > 5 min →
  cámara probablemente colgada (esperar 30 FPS).
- `rate(vision_image_upload_errors_total[5m]) > 0.5` → backend
  no acepta uploads; revisar `/v1/media/assets`.
- `vision_window_size_avg > 25` durante > 30 min → demasiada
  actividad o modelo falsa-positivando; revisar.

---

## 12. Privacidad y compliance

Reproduce y expande [`hardware-spec.md §8`](./hardware-spec.md#8-seguridad-y-multi-tenancy).

### 12.1 Datos sensibles potenciales

Las imágenes de la AI Camera **pueden contener personas**
(trabajadores agrícolas, visitantes del predio, niños del entorno).
Aunque el payload MQTT por contrato **nunca** transporta el frame
crudo, las **imágenes recortadas subidas a `/v1/media/assets`** sí
pueden contener identificación visual de personas. Esto las pone
bajo:

- **GDPR / RGPD** en despliegues europeos.
- **LOPD / LOPDGDD** en España.
- **Ley 8968** (Costa Rica) y equivalentes regionales en LATAM.
- **CCPA** en California.

### 12.2 Políticas obligatorias

| Política | Implementación | Status |
|---|---|---|
| **Retención máxima 30 días** en `media_assets`. | Job programado en el backend que purge `media_assets` con `created_at < NOW() - INTERVAL '30 days'`. | **TODO backend.** No implementado en V1. Documentado como pendiente en [`hardware-spec.md §8`](./hardware-spec.md#8-seguridad-y-multi-tenancy). |
| **Cascada al soft-delete de la organización.** | El soft-delete de `organizations` ya existe; añadir trigger o helper en `provisioning_service.py` que purgue los `media_assets` físicos (filesystem o S3) al soft-delete. | **TODO backend.** |
| **Cifrado at-rest.** | V1 (filesystem local): permisos `0640` + user dedicado. V1 prod (S3): SSE-S3 o SSE-KMS. | **TODO infra.** No bloquea V1 dev. |
| **Acceso restringido por org.** | El endpoint `GET /v1/media/assets/{ref}` debe validar que el JWT del solicitante pertenece a la misma org que el asset. | **TODO backend.** Endpoint no existe aún en V1. |
| **Borrado por petición del usuario.** | Endpoint `DELETE /v1/media/assets/{ref}` con audit. | **TODO backend.** Necesario para cumplir derecho de supresión RGPD. |

### 12.3 Recomendación operacional (no implementación)

Si el modelo activo detecta personas (SSD MobileNet sí lo hace; un
modelo agrícola custom puede no hacerlo), recomendar al cliente:

- **Cartelería visible en el acceso al predio**: "Aviso: zona con
  videovigilancia para fines de seguridad agronómica. Las imágenes
  se conservan máximo 30 días."
- **Consentimiento explícito de trabajadores fijos** en el contrato
  laboral (alcance local).
- **Documentación de la finalidad** del tratamiento de datos:
  vigilancia perimetral + alertas de fauna invasora — no
  productividad individual del trabajador.

Esto es **informativo, no implementado por el firmware**. Forma parte
del onboarding comercial.

### 12.4 Bypass de privacidad — opción de despliegue

Para clientes que prefieran no detectar personas (granjas
totalmente automatizadas sin trabajadores en frame), recomendar
desplegar un modelo custom (post-AITRIOS) entrenado **sólo** con
clases agrícolas (cultivos, plagas, fenología). El SSD COCO se
reemplaza con un `.rpk` que jamás emite la clase `person`. Esto
ofrece privacy-by-design.

---

## 13. Decisiones a validar con hardware real

Formato consistente con
[`firmware-pi5-design.md §13`](./firmware-pi5-design.md#13-decisiones-a-validar-con-hardware-real)
y [`lora-bridge-design.md §12`](./lora-bridge-design.md#12-decisiones-a-validar-con-hardware-real):
qué se asume, cómo se valida, qué hacer si falla.

### 13.1 FPS real con SSD MobileNet 320×320

- **Asunción.** ~30 FPS sostenidos. CPU del Pi < 5 %.
- **Cómo se valida.** Ejecutar el agente durante 5 min con la cámara
  apuntando a una escena dinámica (gente caminando); medir
  `rate(vision_frames_processed_total[1m])` y `top -p $(pgrep -f
  agroflow-edge)` para CPU. Probar también a 640×640 si el
  modelo lo soporta y comparar.
- **Si falla** (FPS < 20 con CPU < 30 %): el sensor o la integración
  Picamera2 están saturados; bajar la resolución `main` a 320×240;
  forzar `picam2.create_preview_configuration(buffer_count=4)` para
  evitar contención de buffers; última opción, cambiar a un modelo
  más ligero (`imx500_network_mobilenet_v2.rpk`).

### 13.2 Calidad de detección con luz natural cambiante

- **Asunción.** El IMX500 maneja exposición y balance de blancos
  automáticamente vía el ISP integrado; las detecciones funcionan
  razonablemente de día y al atardecer. De noche con IR (la AI
  Camera no es IR) las detecciones caen a 0.
- **Cómo se valida.** Sesiones de 1 h al amanecer, mediodía y
  atardecer con un humano caminando a 5 m del campo de visión.
  Medir recall (detecciones / pasadas reales) y precision (≥ threshold
  → realmente persona).
- **Si falla** (recall < 70 % al atardecer): bajar
  `AGROFLOW_VISION_THRESHOLD` de 0.55 a 0.40 (más falsos positivos
  pero menos falsos negativos); para operación nocturna, requiere
  cámara IR adicional (fuera de scope V1/V2).

### 13.3 Falsos positivos en escenarios agrícolas

- **Asunción.** SSD COCO confunde categorías esperadas: tractor
  ≈ "car"/"truck", vaca ≈ "cow" (correcto), gallina ≈ "bird"
  (correcto), gato ≈ "dog" (a veces). Falsos positivos manejables vía
  whitelist en config.
- **Cómo se valida.** 24 h de operación en una finca real con review
  manual de los 100 eventos con mayor score; clasificar cada uno
  como TP / FP. Aceptable: precision ≥ 80 %.
- **Si falla** (precision < 60 %): añadir whitelist de clases en
  config (`AGROFLOW_VISION_ACCEPT_CLASSES=person,car,truck,dog,
  cat,cow,horse,sheep,bird`); cualquier otra clase se descarta en
  `parse_ssd_outputs`. Trabajo futuro: modelo custom entrenado con
  imágenes del cliente.

### 13.4 Latencia end-to-end (detección → app móvil)

- **Asunción.** Mediana < 15 s (10 s de ventana + 1–3 s de bridge
  MQTT + push push a la app). p99 < 30 s.
- **Cómo se valida.** Activar una detección manualmente (caminar
  delante de la cámara); cronometrar desde el paso hasta la
  notificación en el dispositivo móvil que consume `/v1/me` o un
  WebSocket. Repetir 20 veces.
- **Si falla** (p95 > 30 s): bajar `vision_window_s` a 5 s (doble
  de tráfico MQTT, mejor latencia); revisar latencia del WebSocket
  del backend.

### 13.5 Throughput de upload de imágenes con conexión rural

- **Asunción.** Upload de un JPEG ~50 KB completa en < 3 s con
  conexión rural típica (3–5 Mbps de subida sostenida).
- **Cómo se valida.** Activar `upload_threshold=0.5` artificialmente
  para forzar muchos uploads; medir distribución de tiempos del POST
  `/v1/media/assets`. Aceptable: p95 < 5 s.
- **Si falla** (p95 > 10 s, o timeouts frecuentes): bajar quality del
  JPEG a 70; limitar concurrencia con un `asyncio.Semaphore(1)` para
  no saturar la subida; subir el `upload_threshold` a 0.95 para
  generar menos uploads.

### 13.6 Estabilidad de Picamera2 + IMX500 en sesiones de 24 h+

- **Asunción.** Sin memory leaks; sin reboots de la cámara; sin
  necesidad de reinicializar el sensor.
- **Cómo se valida.** Operación continua de 7 días en banco con
  monitoring de `RES` del proceso (`ps -o pid,rss,comm`) y de
  `vision_camera_disconnected_total`. Aceptable: RSS estable ±20 %,
  contador de reconexiones ≤ 1 por día.
- **Si falla** (RSS crece linealmente → leak; o reconexiones > 5/h):
  investigar liberación de `request` (asegurar `request.release()`
  en `finally`); reiniciar la cámara cada N horas como mitigación
  temporal (`picam2.stop(); picam2.start()` cada 6 h).

### 13.7 Behavior del sensor IMX500 a temperatura elevada

- **Asunción.** El NPU del IMX500 funciona dentro de su rango
  operativo (−10 °C a +60 °C) dentro de una caja IP67 expuesta al
  sol; la cámara no añade carga térmica significativa al Pi.
- **Cómo se valida.** Termopar pegado al cuerpo de la cámara; medir
  tras 3 h al sol directo a 30 °C ambiente.
- **Si falla** (temperatura > 60 °C): mover la cámara a sombra
  (montaje bajo alero); añadir ventilación pasiva a la caja IP67;
  separar caja electrónica y caja de cámara para no acumular calor.

### 13.8 Comportamiento ante cambio de modelo en caliente

- **Asunción.** Cambiar `AGROFLOW_VISION_MODEL` + `systemctl restart
  agroflow-edge` carga el nuevo modelo en < 10 s sin requerir reboot
  del Pi.
- **Cómo se valida.** Probar las 5 transiciones obvias entre los
  modelos de §5.1, midiendo el tiempo desde `restart` hasta primer
  `vision_event_published`.
- **Si falla** (carga > 30 s o cuelgue): documentar como restricción
  operacional (cambio de modelo requiere ventana planificada);
  investigar si requiere `imx500-tools` ejecutarse aparte para
  flashear el sensor antes del start del proceso.

---

## 14. Riesgos y trabajo futuro

### 14.1 Modelos custom para casos agrícolas reales

Entrenar para detección de **plagas específicas** (Diabrotica, mosca
blanca, ácaros) o **estados fenológicos** (floración, madurez,
estrés hídrico) requiere:

- Dataset etiquetado por agrónomos (cientos a miles de imágenes
  bien anotadas por clase).
- Paso por **AITRIOS de Sony** para compilar a `.rpk` (servicio
  cloud + toolchain local).
- Validación en campo (precision/recall en finca real).

Es trabajo grande, post-MVP. Una vez disponible un `.rpk` propio, el
agente lo carga con el mismo mecanismo (`AGROFLOW_VISION_MODEL` →
nuevo path) — el contrato no cambia.

### 14.2 Tracking de objetos entre frames

Reduce ruido (1 evento por track vs. N eventos por detección).
Modelos con tracker integrado (ej. YOLOv8 con BoT-SORT)
compilables al IMX500 en versiones recientes del SDK. Investigar
viabilidad en V2.

### 14.3 Streaming HLS adicional

Si el cliente pide "ver lo que la cámara ve **ahora mismo**" desde
la app, requiere componente adicional **MediaMTX** (módulo `media`
del backend, planificado en [`backend-blueprint.md §6.7`](./backend-blueprint.md#67-media-v1)
como V1, no implementado todavía). El `vision_agent` **no** hace
streaming por sí mismo — eso sería un proceso aparte (`rpicam-vid
| ffmpeg → MediaMTX`). Convivencia: dos consumidores de la misma
cámara puede no ser viable sin V4L2 loopback. Trabajo futuro.

### 14.4 Múltiples modelos simultáneos

El IMX500 soporta hot-swap de modelos pero **no concurrencia real**:
para correr "detección de animales + detección de plagas" en
paralelo, hay dos opciones:

1. **Modelos multi-task** entrenados a propósito (un solo `.rpk`,
   varias cabezas de salida).
2. **Dos cámaras** en CAM0 y CAM1 con dos instancias del
   `vision_agent` (cada una con su `AGROFLOW_SENSOR_VISION_EVENT_ID`).

Ambas son V2+.

### 14.5 OTA de modelos `.rpk`

Push remoto desde el backend cuando hay un modelo nuevo. Mismo
mecanismo que el OTA de firmware pendiente
([`hardware-spec.md §9`](./hardware-spec.md#9-operación-observabilidad-y-mantenimiento)).
Tópicos sugeridos:

```
agroflow/<orgId>/<deviceId>/model/manifest   (server → device, retain)
agroflow/<orgId>/<deviceId>/model/status     (device → server)
```

El agente descargaría el `.rpk` por HTTPS, validaría firma, lo
movería a `/usr/share/imx500-models/`, actualizaría `.env` y
solicitaría restart. Trabajo grande, V3.

### 14.6 Captura programada (timelapse, snapshot bajo demanda)

Útil para evidencia agronómica: una foto del cultivo cada hora,
todas guardadas con su timestamp para construir un timelapse de
crecimiento. No implementado en V1; el `vision_agent` se centra en
eventos de inferencia. Trabajo futuro: nuevo subsistema
`timelapse_agent` que comparte la cámara (problemas de concurrencia
ya mencionados en §14.4).

### 14.7 Audit trail de revisión humana

Cuando un operador revisa un evento de detección y lo marca como
"falso positivo" en la UI, esta señal debería retroalimentar el
sistema (en V3+: re-entrenar modelo custom; en V2: ajustar
thresholds por sensor). No implementado en V1, pero la estructura
de `quality_flag` ya permite marcar tras revisión:

- `q = 32` (lectura sintética / no usar en reglas) puede aplicarse
  a posteriori a un `vision_event` rechazado por revisión
  ([`data-model-spec.md §7.6`](./data-model-spec.md#76-tabla-de-quality_flag-canónica)).

---

> **Final.** Cuando V2 se aborde, el flujo es: instalar la AI Camera
> en una Pi 5 de pruebas, validar §13.1–§13.6 (validar §13.7–§13.8
> es opcional para arranque), refinar umbrales en caso necesario,
> traducir el pseudocódigo de §6 a Python (~400–600 LoC estimadas),
> reemplazar el cuerpo del stub
> [`firmware-pi5-design.md §11.3`](./firmware-pi5-design.md#113-vision_agentpy-stub-v1)
> y mantener verde el test `tests/test_stubs.py` actualizándolo a
> tests de comportamiento real (mockeando Picamera2 con un fake
> que entregue tensores prefabricados).
