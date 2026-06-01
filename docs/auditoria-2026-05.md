# Auditoría del Backend AgroFlow — Mayo 2026

> **Objetivo**: refinar lo que ya está antes de agregar features nuevas.
> Reporte de análisis estático del repo en su estado actual (commit `8d95030`
> + cambios sin commitear). Tests no se pudieron ejecutar dentro del sandbox
> (PyPI bloqueado); los hallazgos vienen de lectura directa del código.

---

## TL;DR — Veredicto

El backend está **sólido en su núcleo** y muy cerca del "100%" que pides.
Identity, farms, devices, telemetry (con un TODO), alerts e irrigation
(commands) están completos y bien diseñados. La auditoría detecta:

- **3 problemas CRÍTICOS** que hay que tapar antes de cualquier deploy nuevo (CI roto, `.dockerignore` truncado, `.gitignore` truncado).
- **7 GAPS funcionales** del blueprint que quedaron sin implementar y que el frontend probablemente va a necesitar pronto.
- **~6 deudas técnicas pequeñas** que conviene limpiar si quieres dejar el repo "al 100".
- Varias cosas que parecían bugs en una primera pasada **NO lo son** (las listo abajo para evitar trabajo innecesario).

No encontré bugs ocultos serios en la lógica de negocio. La arquitectura
multi-tenant, el ciclo de comandos (queued → dispatched → ack), el motor
de alertas y la persistencia de telemetría están bien.

---

## 1. Inventario rápido

| Capa | Estado | Notas |
|---|---|---|
| Identity (auth, JWT, refresh) | ✅ Completo | Argon2id, refresh rotation, rate limit |
| Farms + Zones | ✅ Completo | Soft delete, regeneración de system rules al cambiar thresholds |
| Devices (base + templates + actuators + provisioning) | ✅ Completo | Códigos `AGR-XXXX-XXXX`, claim flow |
| Telemetry (subscriber MQTT + history + latest) | ⚠️ 95% | Único TODO: rangos hardcodeados (ver §3.1) |
| Irrigation Commands (run, get, list, ack) | ✅ Completo | Lifecycle completo: ack_service maneja `.../state` |
| Alert Rules + Alert Engine | ✅ Completo | Dedup 6h, snooze, system rules desde thresholds |
| Alerts (ack/resolve/reopen/snooze) | ✅ Completo | — |
| Audit logs | ✅ Completo | Sin commit propio, atómico con la op padre |
| Realtime events (publisher MQTT a `agroflow/<org>/events/...`) | ✅ Completo | El frontend se suscribe directo al broker WS:9001 (esto es por diseño, no falta WS en backend) |
| Media | 🟡 v1 stub intencional | Solo modelo `media_assets`; integración MediaMTX queda para v1 |
| API layer (deps, errors, middleware, rate_limit, security_headers) | ✅ Completo | — |
| Core (db, security, scheduler, metrics, logging, request_context) | ✅ Completo | — |
| Alembic (11 migraciones) | ✅ Ordenadas | `0001`..`0011`, sin conflictos |
| Tests | ⚠️ ~70% cobertura funcional | Falta multi-tenancy, command lifecycle, password reset |
| Deploy (Fly.io) | 🔴 Workflow roto | `deploy.yml` está truncado a `run: fly` |

---

## 2. 🔴 CRÍTICOS — arreglar antes de cualquier push a `main`

Estos hallazgos vienen del estado **sin commitear** del repo (`git status`). Parece que algún editor truncó archivos al guardar.

### 2.1 `.github/workflows/deploy.yml` — CI/CD roto

Diff actual:
```yaml
- name: Deploy backend
  env:
    FLY_API_TOKEN: ${{ secrets.FLY_API_TOKEN }}
  run: fly                ← ¡SOLO "fly" SIN ARGUMENTOS!
```

La versión en `HEAD` (correcta) decía:
```yaml
  run: flyctl deploy --remote-only --config deploy/fly/api/fly.toml

- name: Smoke test
  run: |
    sleep 10
    curl -fsSL https://agroflow-api.fly.dev/health | tee /tmp/health.json
    grep -q '"db": *true' /tmp/health.json || { exit 1; }
```

**Consecuencia**: cualquier push a `main` que toque `src/**`, `Dockerfile`, `alembic/**`, o `pyproject.toml` va a fallar el workflow (o peor, va a pasar verde sin desplegar nada, porque `fly` sin args solo imprime help y exitcode 0).

**Fix**: revertir a la versión de `HEAD` o equivalente.

### 2.2 `.dockerignore` truncado

Estado actual: las últimas 9 líneas se reemplazaron por `.` solo. Eso significa que el Docker build **NO está excluyendo**:

- `infra/mosquitto/passwords` ← **credenciales en la imagen**
- `infra/mosquitto/data/` y `infra/mosquitto/log/`
- `docker-compose.yml`
- `.coverage` y `htmlcov/`

Si haces `docker build` ahora mismo, el archivo `passwords` con la pass de Mosquitto se empaqueta dentro de la imagen `agroflow-api`. **No es vector inmediato de explotación** porque la imagen no se publica, pero es violación clara de higiene.

**Fix**: restaurar las exclusiones desde `HEAD`.

### 2.3 `.gitignore` truncado

Mismo patrón: las últimas 9 líneas se cortaron. Hoy NO se ignora:

- `uv.lock`, `poetry.lock`
- `.dmypy.json`, `dmypy.json`
- `.python-version`

**Fix**: restaurar desde `HEAD`.

### 2.4 Scripts de deploy truncados (cosmético)

- `deploy/fly/scripts/deploy-all.ps1`: faltan las 7 líneas finales que imprimen las URLs (`Backend: …/health …/docs …/metrics`). No rompe el script, solo no orienta al operador después del deploy.
- `deploy/fly/scripts/e2e-tests.ps1`: las últimas 11 líneas con instrucciones de prueba MQTT manual están cortadas (`Write-Host "  El br` queda abierto). Tampoco rompe ejecución, pero deja la salida fea.

**Fix**: restaurar desde `HEAD`.

### 2.5 `deploy-db.yml` y `deploy-mqtt.yml`

Git los marca como "binary" porque hay líneas con whitespace al final y falta `\n` final, pero **el contenido funcional está intacto**. No es bug.

---

## 3. 🟡 GAPS FUNCIONALES — promesas del blueprint sin implementar

Estos son endpoints/funciones que el blueprint anuncia (§6, §8) pero no existen en el código. Decidir cuáles son MVP vs cuáles son v1+ es tu llamada — los listo todos:

### 3.1 Validación de rangos hardcodeada en telemetría 🔴 (TODO declarado)

**Archivo**: `src/agroflow/modules/telemetry/service.py:248-272`

```python
def _check_range(self, sensor_type: str, v: float) -> bool:
    """... Hardcoded por simplicidad — debería leer de
    sensor_types.min_value / max_value. TODO en Fase 4."""
    ranges: dict[str, tuple[float, float]] = {
        "air_temperature": (-40, 85),
        # ... 11 más ...
    }
```

**Impacto**: agregar un nuevo `sensor_type` (ej. `co2_ppm`, `luminosity_lux`) requiere modificar este archivo. Hay una tabla `device_templates.hardware_json` que ya guarda specs por sensor — sería lo natural leer min/max desde ahí.

**Esfuerzo**: 2-3 horas (mover ranges a un campo en el template o a `peripherals_json`, escribir helper, escribir test).

### 3.2 `GET /v1/zones/{id}/dashboard` — falta el agregado de pantalla principal

**Blueprint línea 629**: "Agregado para pantalla principal: últimas lecturas, estado actuadores, alertas abiertas, últimas ejecuciones de regla".

Hoy el frontend tendría que hacer 4 requests (`/v1/telemetry/latest`, `/v1/actuators`, `/v1/alerts`, `/v1/commands`) y juntarlos. Probablemente es lo que ya estés haciendo, pero el endpoint anunciado no existe.

**Esfuerzo**: 4-6 horas (router + service + tests).

### 3.3 `POST /v1/rules/irrigation` — reglas de **riego automático** no existen

Existe `alert_rules` (riego *manual* + alertas), pero las reglas que **disparan comandos automáticos** (ej. "si humedad < 30% por 5 min, abrir válvula 5 min") **no están implementadas**.

El blueprint las menciona como parte del MVP (§22 v0). Esto es probablemente lo más importante de la lista si tu producto se vende como "riego automático".

**Esfuerzo**: 1-2 días (modelo `IrrigationRule`, schema, repo, service que genera comandos `source=rule`, job APScheduler que evalúa cada N segundos, tests).

### 3.4 `POST /v1/devices/{id}/rotate-credentials` — falta

**Blueprint línea 637**. Para revocar credenciales MQTT de un device comprometido sin tener que borrar y re-claim.

**Esfuerzo**: 2-3 horas.

### 3.5 `POST /v1/devices/{id}/sensors` — falta

**Blueprint línea 638**. Hoy los sensores se crean al `register` desde el template. No hay forma de agregar un sensor después (ej. el agricultor conecta un nuevo sensor I2C a una Pi ya provisionada).

**Esfuerzo**: 3-4 horas.

### 3.6 `DELETE /v1/commands/{id}` — cancelar comando queued

Si publicas un comando y la Pi está offline, queda `queued/dispatched` hasta el TTL (60 min) y se marca `expired`. No hay forma de cancelarlo manual.

**Esfuerzo**: 2-3 horas.

### 3.7 `PATCH /v1/me` — actualizar perfil

**Blueprint línea 620**. Hoy un usuario no puede cambiar su nombre, idioma, timezone, etc. Solo registrar uno nuevo.

**Esfuerzo**: 2 horas.

### 3.8 Limpieza automática de sesiones JWT expiradas

La tabla `sessions` acumula filas con `expires_at` pasado. No hay job que las purgue. No es crítico (no afecta correctness), pero crece la tabla indefinidamente.

**Esfuerzo**: 1 hora (job en `apscheduler`).

---

## 4. 🟢 DEUDA TÉCNICA — pulir si quieres dejar el repo "limpio"

### 4.1 Tres `try/except Exception: pass` silenciosos en métricas

- `src/agroflow/modules/irrigation/command_service.py:267`
- `src/agroflow/modules/alerts/service.py:257`
- `src/agroflow/api/middleware.py:155`

Patrón:
```python
try:
    metric.labels(...).inc()
except Exception:
    pass        # ← traga errores
```

Es defendible (las métricas no deben tumbar la request), pero **lo correcto** es `log.warning("metric_failed", error=str(exc))` para no perder señal cuando Prometheus se desconfigure.

**Esfuerzo**: 30 minutos.

### 4.2 Cache VPD en memoria (`telemetry/service.py:85`)

```python
self._th_cache: dict[uuid.UUID, dict[str, tuple[float, datetime]]] = defaultdict(dict)
```

Se pierde con cada redeploy. En la práctica no es problema porque T y HR vienen cada pocos segundos y se rellena rápido. Pero si reinicias mid-day pierdes ~30 segundos de derivaciones VPD.

**Esfuerzo**: opcional, low priority. Mover a Redis o tabla `derivation_state` si te molesta.

### 4.3 Tests faltantes que sí están en scope

Cobertura actual no tiene:
- Test de **violación multi-tenant** (intentar ack una alerta de otra org → 404)
- Test de **command lifecycle completo** (queued → dispatched → ack via state topic → asserts en DB)
- Test de **password-reset flow** (request → token → confirm)
- Test de **payload MQTT malformado** en telemetry (asserts `Q_SCHEMA_VIOLATION`)
- Test del job **`expire_stale_commands_job`** (avanzar reloj, llamar, ver `expired`)

**Esfuerzo**: 4-6 horas para los cinco juntos.

### 4.4 Rol `agronomist` y los comandos manuales

`command_service.py:45`:
```python
_RUN_ROLES = {"owner", "admin", "operator"}  # agronomist NO ejecuta comandos manuales
```

Es decisión consciente (el comentario lo dice). Pero el blueprint §10 dice "agronomist puede operar reglas y comandos en sus zonas asignadas". O actualizas el blueprint para reflejar la decisión, o agregas `agronomist` al set. **No es bug, es decisión a documentar.**

### 4.5 Idempotencia de comandos: probada parcialmente

El servicio acepta `idempotency_key` pero **el endpoint `POST /v1/commands` no lee el header `Idempotency-Key`** — solo lo recibe si está en el body. Si esperas que el frontend lo mande como header HTTP (estilo Stripe), no está cableado.

Verificar en `command_router.py` si esto importa para tu cliente.

**Esfuerzo**: 1 hora.

---

## 5. 🔵 FALSOS POSITIVOS — cosas que parecen bugs y no lo son

Por si miras el código y te preguntas:

| Sospecha | Realidad |
|---|---|
| "Command ACK no tiene handler" | ✅ Sí lo tiene: `irrigation/ack_service.py` con `handle_state`, llamado desde `telemetry/subscriber.py:131` cuando llega `agroflow/.../state`. |
| "Realtime no tiene WebSocket en el backend" | ✅ Es por diseño. El frontend se conecta directo a Mosquitto via WebSocket (`ws://...:9001`). El backend solo emite a topics MQTT y deja que el broker haga fan-out. |
| "Duration de command no se valida en el service" | ✅ Pydantic valida `ge=1, le=3600` en `IrrigationRunIn.duration_s` antes de entrar al service. La constraint DB es defense-in-depth. |
| "Media está incompleto" | ✅ Es v1 a propósito (`models.py` documenta "Sólo definimos la tabla para que la base de datos esté lista. La lógica real (integración con MediaMTX) llega en v1"). |
| "Rate limiter no escala" | ✅ Es MVP a propósito. Para multi-instancia, el blueprint dice ponerlo en nginx/traefik. |

---

## 6. Comandos para que valides tú mismo (en tu máquina)

Como no pude correr nada en el sandbox, dejo los comandos para que repliques la validación:

```powershell
# 1. Verificar lo que está sin commitear
cd C:\GITHUB\Backend-AgroFlow
git status
git diff .github/workflows/deploy.yml      # debería mostrar el "run: fly" roto
git diff .dockerignore                      # debería mostrar el truncamiento
git diff .gitignore

# 2. Restaurar los archivos rotos (si quieres revertir)
git checkout HEAD -- .github/workflows/deploy.yml .dockerignore .gitignore
git checkout HEAD -- deploy/fly/scripts/deploy-all.ps1 deploy/fly/scripts/e2e-tests.ps1

# 3. Activar venv y correr la suite
.\.venv\Scripts\Activate.ps1
pytest tests/ -v --cov=agroflow --cov-report=term-missing

# 4. Lint y type-check
ruff check src tests
black --check src tests
mypy src
```

---

## 7. Recomendación priorizada para "llegar al 100%"

Si te pones a esto en orden, en **~3 días de trabajo enfocado** dejas el repo limpio:

### Día 1 (2-3 horas) — Crítico

1. Restaurar `.dockerignore`, `.gitignore`, `.github/workflows/deploy.yml`, scripts de deploy (§2).
2. Commit + push + verificar que el workflow de Fly funciona.

### Día 1-2 (1 día) — Gaps funcionales prioritarios

3. Implementar `GET /v1/zones/{id}/dashboard` (§3.2). El frontend lo va a agradecer.
4. Mover validación de rangos a templates (§3.1). Tapa el TODO declarado.
5. Implementar `PATCH /v1/me` (§3.7) y `DELETE /v1/commands/{id}` (§3.6).

### Día 2-3 (1-2 días) — Decisión de scope

6. ¿Reglas de riego automático (§3.3)? Si tu producto las vende, **es bloqueante**. Si las reglas viven en la Pi como dice el blueprint ("offline-first en el edge"), entonces este endpoint sólo administra reglas, no las ejecuta — y el alcance baja a ~4 horas.

### Día 3 (medio día) — Limpieza

7. Reemplazar los tres `except Exception: pass` por logs (§4.1).
8. Agregar los tests faltantes prioritarios (§4.3): multi-tenancy y command lifecycle.

### Opcional / v1

- `POST /v1/devices/{id}/rotate-credentials` (§3.4)
- `POST /v1/devices/{id}/sensors` (§3.5)
- Cleanup de sesiones expiradas (§3.8)
- Media module (intencional, v1+)

---

## 8. Lo que NO cambiaría

Para que no caigas en la tentación de "refactor por refactor":

- **La estructura modular** está bien — no la rompas para "DDD puro".
- **El subscriber MQTT en el mismo proceso de FastAPI** es decisión consciente (lifespan lo arranca). Separarlo a un worker propio es un v1+.
- **El cache de reglas en memoria con TTL 30s** es suficiente para MVP.
- **El uso de SQLite en tests + compiladores PG-only** es ingenioso y rápido. Mantener.
- **UUID v7 + `time-bucket` de Timescale** son decisiones correctas, no las toques.

---

**Fin del reporte.** Si me confirmas cuáles ítems quieres atacar, los implemento en un solo commit como acordamos.

---

## Adenda 2026-05-23 — Día 5: estado real de §3.4–§3.7 (4 endpoints del MVP)

Al implementar se constató que **los 4 endpoints ya existían** (PATCH /v1/me,
POST /v1/devices/{id}/sensors, DELETE /v1/commands/{id}, POST
/v1/devices/{id}/rotate-credentials). Se cerraron los gaps reales:

- **add_sensor**: ahora valida `sensor_type` contra el catálogo
  (`sensor.invalid_type`), `unit` contra `unit_canonical`/`unit_aliases`
  (`sensor.unit_mismatch`), setea `sensor_type_id`, soporta `Idempotency-Key` y
  devuelve `SensorCreatedOut` (shape completo).
- **cancel**: body opcional `reason`, columnas `cancelled_at/by` +
  `cancellation_reason` (migración `0011`), código `command.not_cancellable`,
  respuesta `CommandCancelOut`.
- **rotate-credentials**: rate-limit 3/5min + campo `note`.

**Limitación documentada (rotate-credentials):** el endpoint rota el hash en DB
y devuelve la password una vez, pero **no sincroniza el broker Mosquitto**
(reescritura del passwords file + reload). En entornos managed (Fly.io) el
`docker exec -HUP` no aplica. Hasta implementar esa sincronización, la nueva
credencial requiere **reflejarse manualmente en el broker**. Queda como TODO
operativo (ver `note` de la respuesta y notas-pre-hardware.md §Día 5).

**Decisión (cancel):** no se publica mensaje de cancelación a MQTT; sólo se
persiste y se emite el evento realtime interno, para no acoplar el endpoint a la
disponibilidad del broker.
