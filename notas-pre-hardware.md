# Notas pre-hardware — Auditoría de migraciones y seeds (Sprint 2)

> Fecha de auditoría: 2026-05-23
> Base de datos: `agroflow` (TimescaleDB local, `localhost:5432`)
> Revisión actual de la DB: **`0010_devices_mqtt_password_hash` (head)** — DB totalmente al día.

---

## 1. Migraciones aplicadas

La DB está en **head**. El sprint asumía un rango `0001…0007`, pero el repo ya
tiene **10 migraciones (0001…0010)** y **todas están aplicadas**:

| Rev | Descripción | Estado |
|-----|-------------|--------|
| 0001_initial_schema | Esquema inicial | ✅ aplicada |
| 0002_devices_extension | devices: transport, role, meta, hardware_uid, template_id | ✅ aplicada |
| 0003_catalogs | catalogs (device_templates + sensor_types) **con seeds** | ✅ aplicada |
| 0004_zones_rich_fields | zones: campos enriquecidos para el frontend | ✅ aplicada |
| 0005_rules_source | rules: discriminar reglas system vs user | ✅ aplicada |
| 0006_alerts_snooze | alerts: snooze + índice de dedup | ✅ aplicada |
| 0007_provisioned_devices | provisioned_devices: códigos preasignados para claim por QR | ✅ aplicada |
| 0008_command_cancelled | commands.status: añade `cancelled` al CHECK | ✅ aplicada |
| 0009_continuous_aggregates | continuous aggregates buckets 5m, 1h, 1d | ✅ aplicada |
| 0010_devices_mqtt_password_hash | devices.mqtt_password_hash (formato Mosquitto) | ✅ aplicada |

**No falta ninguna migración por aplicar.**

---

## 2. Tablas existentes

Total: **19 tablas** en el esquema `public`.

### Tablas críticas (todas presentes ✅)
`organizations, users, sessions, farms, zones, devices, sensors, actuators,
commands, rules, rule_executions, alerts, audit_log, telemetry_readings`

### Tablas opcionales
| Tabla | Estado |
|-------|--------|
| device_templates | ✅ presente |
| sensor_types | ✅ presente |
| provisioned_devices | ✅ presente |
| **provisioning_batches** | ❌ **NO existe** |

### Extras presentes (no listadas en el sprint)
- `media_assets` — presente (probablemente para imágenes/eventos de cámara).
- `alembic_version` — tabla de control de Alembic.

> ⚠️ `provisioning_batches` no existe en la DB. No hay migración que la cree
> (las migraciones llegan a 0010 y ninguna la genera). Si el flujo de claim por
> lotes/QR la requiere, **falta crearla** (migración + posible seed). Si el claim
> usa solo `provisioned_devices` por código individual, no es bloqueante.

---

## 3. Seeds cargados

### 3.1 Plantillas de dispositivos (`device_templates`, is_preset = true)

8 presets cargados. Los 6 esperados están **todos presentes** (✅), más 2 extra:

| vendor | model_code | device_kind | esperado |
|--------|-----------|-------------|----------|
| Raspberry Pi | pi5-4gb | pi | ✅ |
| Raspberry Pi | pi5-8gb | pi | ✅ |
| Raspberry Pi | pi5-gateway-lora | gateway | ✅ |
| Raspberry Pi | pi5-ai-camera | pi | ✅ |
| Seeed | xiao-esp32c3-bme280 | mcu | ✅ |
| Seeed | xiao-esp32c3-lora-bme280 | mcu | ✅ |
| Raspberry Pi | pi-ai-cam-imx500 | camera | extra |
| Seeed | xiao-esp32c3-relay | mcu | extra |

### 3.2 Tipos de sensores (`sensor_types`)

**20 entradas** (cumple el mínimo esperado de 20). Todos los códigos nombrados en
el sprint están presentes: `air_temperature`, `humidity`, `pressure`,
`vision_event`, `lora_link`, `cpu_temp`, `battery_v`, `rssi` ✅.

| category | code | value_kind | unit_canonical |
|----------|------|-----------|----------------|
| derived | gdd_accumulated | num | C-day |
| environmental | air_temperature | num | C |
| environmental | humidity | num | %RH |
| environmental | light_intensity | num | lux |
| environmental | pressure | num | hPa |
| environmental | rainfall_24h | num | mm |
| environmental | vpd | num | kPa |
| environmental | wind_speed | num | m/s |
| radio | lora_link | json | link |
| radio | rssi | num | dBm |
| soil | ec | num | mS/cm |
| soil | ph | num | pH |
| soil | soil_moisture | num | % |
| soil | soil_temperature | num | C |
| system | battery_v | num | V |
| system | cpu_load | num | % |
| system | cpu_temp | num | C |
| system | disk_free | num | MiB |
| system | mem_free | num | MiB |
| vision | vision_event | json | event |

### 3.3 Versión de Alembic (`alembic_version`)
```
0010_devices_mqtt_password_hash
```

---

## 4. Qué falta / pendientes para el flujo de claim

1. **`provisioning_batches`** — no existe. Decidir si el flujo de claim la
   necesita; si sí, crear migración (y seed si aplica). Si el claim opera solo
   con `provisioned_devices` por código, no bloquea.
2. **Migraciones y seeds base: completos.** Todo `0001…0010` aplicado; templates
   y sensor_types sembrados correctamente.
3. **Listo para hardware:** los presets `pi5-*` y `xiao-esp32c3-*` que coinciden
   con el hardware objetivo ya están en la DB, por lo que el claim debería poder
   resolver `template_id` para esos dispositivos.

---

## Comandos de verificación usados (para reproducir)

```powershell
$env:DATABASE_URL="postgresql+asyncpg://agroflow:changeme-strong@localhost:5432/agroflow"
python -m alembic current
python -m alembic history
```

```bash
docker compose exec -T timescaledb psql -U agroflow -d agroflow -c \
  "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1;"
docker compose exec -T timescaledb psql -U agroflow -d agroflow -c \
  "SELECT vendor, model_code, device_kind FROM device_templates WHERE is_preset=true ORDER BY 1,2;"
docker compose exec -T timescaledb psql -U agroflow -d agroflow -c \
  "SELECT code, category, value_kind, unit_canonical FROM sensor_types ORDER BY category, code;"
docker compose exec -T timescaledb psql -U agroflow -d agroflow -c \
  "SELECT * FROM alembic_version;"
```

---

# Día 5 — 4 endpoints del MVP (PATCH /me, add_sensor, cancel, rotate)

> Fecha: 2026-05-23. Estado al iniciar: **los 4 endpoints ya existían** en el
> repo (la auditoría que los marcaba como gaps estaba desactualizada). Este día
> se cerraron los gaps reales de `add_sensor` y `cancel` al contrato, se
> endureció `rotate`, y se documentó el resto. Migración nueva: `0011`.

## (a) Limitación de `POST /v1/devices/{id}/rotate-credentials` en entornos managed

El endpoint **rota el hash en DB**, aplica **rate-limit (3/5 min)**, audita
(sin la password) y devuelve la nueva password en claro **una sola vez** con un
campo `note`. **NO sincroniza el broker Mosquitto** (no reescribe
`infra/mosquitto/passwords` ni recarga el broker). Razón: el `docker exec ... -HUP`
sólo aplica en local con Docker Compose; en entornos managed (Fly.io) no hay
acceso al contenedor del broker. Mientras la sincronización con el broker no se
implemente, **la nueva credencial no será aceptada por Mosquitto** hasta
reflejarla manualmente. El helper `devices/mqtt_password.py` ya genera el hash
PBKDF2-SHA512 estilo Mosquitto y compone la línea del passwords file; lo que
falta es el paso de escritura atómica + reload, dejado como **TODO operativo**.

## (b) Decisión sobre publish MQTT en `DELETE /v1/commands/{id}`

**No se publica** un mensaje de cancelación al broker. La cancelación persiste
`status='cancelled'` + `cancelled_at/by` + `cancellation_reason` y emite el
evento realtime interno (`_emit`), pero **no** envía `{"action":"cancel"}` por
MQTT. Razón: evitar acoplar el endpoint a la disponibilidad del broker (mismo
criterio que rotate) y mantener la operación 100% transaccional en DB. Publicar
la cancelación al edge queda como mejora futura (cuando esté el flujo de ack del
actuador maduro).

## (c) Desviaciones del prompt (con justificación)

1. **Los 4 endpoints ya existían** → no se reimplementaron desde cero; se
   cerraron gaps. `rotate` y `PATCH /me` se mantuvieron acotados por decisión
   explícita (minimizar riesgo de regresión sobre endpoints estables).
2. **`PATCH /v1/me` no soporta `language`/`timezone`**: la tabla `users` no
   tiene esas columnas. Por instrucción del propio prompt ("detener y reportar:
   requiere migración separada fuera de alcance"), sólo se actualiza
   `full_name`. La validación IANA de `timezone` no aplica sin la columna.
   El audit usa la acción ya existente `user.patch_self` (no `user.update_profile`).
3. **Respuesta en camelCase, no snake_case**: el contrato mostraba ejemplos en
   snake_case, pero todo el módulo (y `claim`/`register`) serializa camelCase
   vía `serialization_alias`. Por "consistencia con el código existente gana",
   `SensorCreatedOut` y `CommandCancelOut` serializan camelCase
   (`sensorTypeId`, `cancelledAt`, …). Los tests existentes ya asumían camelCase.
4. **`add_sensor` devuelve `SensorCreatedOut` (schema nuevo)**, no `SensorBriefOut`:
   se creó un schema dedicado para no alterar el shape de `claim()`/`register`
   (que no se debían tocar).
5. **Migración `0011` (no `0008`)**: la `0008_command_cancelled` ya existía (sólo
   agregó `cancelled` al CHECK). La auditoría de cancelación (`cancelled_at`,
   `cancelled_by`, `cancellation_reason`) y `sensors.idempotency_key` van en una
   migración nueva `0011_cmd_cancel_sensor_idem`. El id se mantuvo ≤32 chars
   porque `alembic_version.version_num` es `varchar(32)`.
6. **Código de error de cancelación**: la impl previa usaba
   `command.actuator_busy`; se cambió a `command.not_cancellable` (contrato) con
   el mensaje "El comando ya está en estado terminal 'X' y no puede cancelarse".
7. **Idempotency-Key en `add_sensor`**: se sigue el patrón de `commands`
   (columna `idempotency_key`); además, si la key se repite con un body
   distinto se devuelve 409 `idempotency.key_conflict` (extra sobre el patrón
   base, que sólo devuelve el existente).

---

# Día 6 — Diseño del firmware Pi 5 (pre-hardware)

Día 6 completado: diseño del firmware Pi 5 documentado en
[`docs/firmware-pi5-design.md`](docs/firmware-pi5-design.md). Pendiente
validar las 7 asunciones de la Sección 13 (consumo eléctrico,
throughput I²C/BME280, latencia UART/DX-LR02, térmica bajo inferencia
IMX500, estabilidad WiFi rural, volumen de logs journald, carga del
modelo `.rpk`) cuando llegue el hardware. Sin código implementado
todavía — el entregable es exclusivamente markdown + pseudocódigo.
También se entrega [`docs/firmware-pi5-checklist.md`](docs/firmware-pi5-checklist.md),
una versión condensada de 1 página con runbook de instalación y
comandos operativos para pegar plastificada dentro de la caja IP67.

---

# Día 7 — Diseño detallado de `lora_bridge` y `vision_agent` (pre-hardware)

Día 7 completado: diseño detallado de `lora_bridge` y `vision_agent`
documentado en [`docs/lora-bridge-design.md`](docs/lora-bridge-design.md)
y [`docs/vision-agent-design.md`](docs/vision-agent-design.md). Ambos
quedan como stubs en el firmware V1 (referencias en
[`docs/firmware-pi5-design.md`](docs/firmware-pi5-design.md) §11) y se
implementan en V2 cuando se valide con hardware real. Cada documento
cierra con una sección de "Decisiones a validar con hardware real"
(8 items en `lora-bridge-design.md` §12; 8 items en
`vision-agent-design.md` §13) que define el plan de verificación
para el momento del aterrizaje del DX-LR02 y la AI Camera IMX500.
Sin código Python implementado todavía — el entregable es
exclusivamente markdown + pseudocódigo estructural, consistente con
el estilo del Día 6.

Decisiones de diseño que se levantan como TODOs para el backend (no
implementados en este día, sólo documentados):

- ACL ampliada del gateway LoRa en `provisioning_service.py::claim(...)`
  cuando el template implica role `backup`/`multipurpose` con periférico
  `dx-lr02` (ver `lora-bridge-design.md` §8.1).
- Posible endpoint `GET /v1/devices?serial_hash=<hex>` para lookup
  individual por hash; alternativa adoptada en V2 es refill total
  horario sin tocar backend (ver `lora-bridge-design.md` §11.3).
- Endpoint `POST /v1/media/assets` (multipart `file + metadata`) y
  contraparte `GET`/`DELETE` con validación por org y job de retención
  de 30 días (ver `vision-agent-design.md` §8.4 y §12.2).

Estas TODOs no bloquean V1 (los stubs duermen) ni V2 inicial (se pueden
implementar en paralelo); pero son pre-condición para una operación
completa con tráfico LoRa real y con imágenes subidas al backend.

---

# Auditoría de documentación — 2026-05-23

Auditoría de documentación completada (2026-05-23): se auditaron los 16
archivos `.md` del repo. Se aplicaron **13 correcciones automáticas** en
7 archivos (rama `chore/docs-audit-2026-05`): paths rotos
`../backend-blueprint.md` → `./backend-blueprint.md` (×4 en
`data-model-spec`, `hardware-spec`, `frontend-alignment`), `../frontend-context.md`
→ `./frontend-context.md` (frontend-alignment), conteo de migraciones
`7→11` (auditoria-2026-05), tabla `device_kind` con `gateway` añadido
(backend-blueprint §7.1), módulo `realtime` añadido a la estructura del
`README.md`, conteo de tablas `16→19` (README), región `gru→dfw` ×4
(fly-deploy-plan), Python `3.13→3.11` ×6 (fly-deploy-plan), nombre repo
`AgroFlow-AI-Backend → Backend-AgroFlow` ×3 (fly-deploy-plan). Se
**difirieron 22 hallazgos** para revisión humana (ver
`docs/auditoria-docs-2026-05.md` §4): reescrituras de prosa, decisiones
de producto, planes de migración cross-document, curaduría de TODOs ya
resueltos. **Documentación general: saludable con desfase localizado**
en `README.md`, `backend-blueprint.md` (stack lib) y `fly-deploy-plan.md`
(versión 2.0 ya desactualizada por `deploy/fly/`). Próximo paso: revisar
los hallazgos diferidos y decidir cuáles aplicar en una segunda pasada;
considerar crear `MQTT_CONTRACT.md` y `CHANGELOG.md` como recomienda el
blueprint §19.3 y §20.3.

---

# Auditoría de documentación — 2026-05-23

Auditoría de documentación completada (2026-05-23): se auditaron los 16
archivos `.md` del repo. Se aplicaron **13 correcciones automáticas** en
7 archivos (rama `chore/docs-audit-2026-05`): paths rotos
`../backend-blueprint.md` → `./backend-blueprint.md` (×4 en
`data-model-spec`, `hardware-spec`, `frontend-alignment`), `../frontend-context.md`
→ `./frontend-context.md` (frontend-alignment), conteo de migraciones
`7→11` (auditoria-2026-05), tabla `device_kind` con `gateway` añadido
(backend-blueprint §7.1), módulo `realtime` añadido a la estructura del
`README.md`, conteo de tablas `16→19` (README), región `gru→dfw` ×4
(fly-deploy-plan), Python `3.13→3.11` ×6 (fly-deploy-plan), nombre repo
`AgroFlow-AI-Backend → Backend-AgroFlow` ×3 (fly-deploy-plan). Se
**difirieron 22 hallazgos** para revisión humana (ver
`docs/auditoria-docs-2026-05.md` §4): reescrituras de prosa, decisiones
de producto, planes de migración cross-document, curaduría de TODOs ya
resueltos. **Documentación general: saludable con desfase localizado**
en `README.md`, `backend-blueprint.md` (stack lib) y `fly-deploy-plan.md`
(versión 2.0 ya desactualizada por `deploy/fly/`). Próximo paso: revisar
los hallazgos diferidos y decidir cuáles aplicar en una segunda pasada;
considerar crear `MQTT_CONTRACT.md` y `CHANGELOG.md` como recomienda el
blueprint §19.3 y §20.3.
