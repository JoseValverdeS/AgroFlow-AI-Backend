# Auditoría de documentación — Mayo 2026

> **Fecha de auditoría:** 2026-05-23.
> **Rama de cambios:** `chore/docs-audit-2026-05` (desde `main` en commit
> `4b1b026 mejoras`).
> **Alcance:** los 16 archivos `.md` del repo, 15 de ellos editables
> (`docs/frontend-context.md` queda fuera por ser fuente externa del
> frontend — ver `frontend-alignment.md §14.4`).
> **Método:** lectura completa + verificación falsable contra el código
> (`pyproject.toml`, `src/agroflow/main.py`, `src/agroflow/modules/*/*.py`,
> `alembic/versions/`, `deploy/fly/*/fly.toml`).

---

## 1. TL;DR

- **Hallazgos totales:** 35.
- **Aplicados como `auto_fix` (esta rama):** 13.
- **Diferidos como `needs_review` (este reporte):** 22.
- **Veredicto:** la documentación está **en general saludable** pero
  **con desfase localizado** en tres puntos: (a) los docs canónicos
  (`backend-blueprint.md`, `data-model-spec.md`) tienen referencias
  cruzadas rotas y conteos numéricos viejos (16 tablas, 7 migraciones)
  que ahora son 19 y 11 respectivamente; (b) `fly-deploy-plan.md`
  todavía documenta la región tentativa `gru` y Python 3.13 cuando la
  realidad real es `dfw` y 3.11; (c) `README.md` lista "siguiente
  entrega" para módulos que ya están en producción (irrigation rules,
  /v1/devices/{id}/rotate-credentials, /v1/devices/{id}/sensors,
  DELETE /v1/commands/{id}, PATCH /v1/me, dashboard). Los docs de
  diseño nuevos (Días 6–7: `firmware-pi5-design.md`,
  `firmware-pi5-checklist.md`, `lora-bridge-design.md`,
  `vision-agent-design.md`) están **bien alineados** y no requieren
  correcciones. Las correcciones aplicadas son todas mecánicas y
  surgicales: paths rotos, conteos numéricos, nombres de
  región/versión/repo desactualizados.

---

## 2. Inventario de archivos auditados

| # | Archivo | Líneas | Última mod. | Estado |
|---|---|---:|---|---|
| 1 | `README.md` | 419 | 2026-05-08 | ⚠️ requiere atención (sección "primera entrega" desfasada; roadmap con hitos completados sin marcar) |
| 2 | `alembic/README.md` | 48 | base | ✅ saludable |
| 3 | `deploy/fly/README.md` | 100 | 2026-05-21 | ✅ saludable (fuente de verdad para región `dfw`) |
| 4 | `docs/auditoria-2026-05.md` | 360 | 2026-05-23 | ⚠️ corregido conteo de migraciones; varias §3 ya cumplidas por adenda |
| 5 | `docs/backend-blueprint.md` | 1482 | 2026-05-08 | ⚠️ requiere atención (stack lib desactualizado, §23 TODOs resueltos sin marcar, ejemplos `device.type` sin `gateway`) |
| 6 | `docs/data-model-spec.md` | 1180 | 2026-05-20 | ⚠️ requiere atención (plan §12 supersedido por frontend-alignment §13; §11.1 lista tablas en migraciones que no se materializaron así) |
| 7 | `docs/firmware-pi5-checklist.md` | 75 | 2026-05-23 | ✅ saludable |
| 8 | `docs/firmware-pi5-design.md` | 1581 | 2026-05-23 | ✅ saludable |
| 9 | `docs/fly-deploy-plan.md` | 1612 | 2026-05-21 | 🔴 desactualizado (región `gru`→`dfw`, Python `3.13`→`3.11`, nombre repo) |
| 10 | `docs/frontend-alignment.md` | 869 | 2026-05-20 | ⚠️ requiere atención (paths rotos corregidos; plan §13 ya no coincide 1:1 con migraciones reales) |
| 11 | `docs/frontend-context.md` | — | 2026-05-20 | 🔒 read-only (frontend-alignment §14.4) — no auditado, no modificado |
| 12 | `docs/hardware-spec.md` | 942 | 2026-05-20 | ⚠️ requiere atención (path roto corregido; §7 menciona subscriber/endpoints como "a crearse" cuando ya existen) |
| 13 | `docs/lora-bridge-design.md` | 1079 | 2026-05-23 | ✅ saludable |
| 14 | `docs/vision-agent-design.md` | 1118 | 2026-05-23 | ✅ saludable |
| 15 | `notas-pre-hardware.md` | 254 | 2026-05-23 | ✅ saludable (bitácora; ampliada al final con esta auditoría) |
| 16 | `scripts/README.md` | 96 | 2026-05-23 | ✅ saludable |

---

## 3. Cambios aplicados (`auto_fix`)

13 correcciones quirúrgicas, todas factuales y mecánicas. Cada una con
verificación contra el código.

| id | archivo | antes | después | verificación |
|---|---|---|---|---|
| **H023** | `docs/data-model-spec.md` línea 5 | `[backend-blueprint.md](../backend-blueprint.md)` | `[backend-blueprint.md](./backend-blueprint.md)` | `ls docs/` confirma que `backend-blueprint.md` vive en `docs/`, no en la raíz. |
| **H024** | `docs/data-model-spec.md` línea 1179 | `[backend-blueprint.md](../backend-blueprint.md)` | `[backend-blueprint.md](./backend-blueprint.md)` | igual que H023. |
| **H025** | `docs/hardware-spec.md` línea 7 | `[backend-blueprint.md](../backend-blueprint.md)` | `[backend-blueprint.md](./backend-blueprint.md)` | igual. |
| **H028** | `docs/frontend-alignment.md` línea 3 | `[frontend-context.md](../frontend-context.md)` | `[frontend-context.md](./frontend-context.md)` | `ls docs/` confirma que `frontend-context.md` vive en `docs/`. |
| **H029** | `docs/frontend-alignment.md` línea 5 | `[backend-blueprint.md](../backend-blueprint.md)` | `[backend-blueprint.md](./backend-blueprint.md)` | igual. |
| **H012** | `docs/auditoria-2026-05.md` línea 43 | `Alembic (7 migraciones)` | `Alembic (11 migraciones)` | `ls alembic/versions/` → 11 archivos `0001`..`0011`. |
| **H013** | `docs/auditoria-2026-05.md` línea 43 | `` `0001`..`0007`, sin conflictos `` | `` `0001`..`0011`, sin conflictos `` | igual. |
| **H018** | `docs/backend-blueprint.md` §7.1 tabla `devices` | `type (pi\|mcu\|camera)` | `type (pi\|mcu\|camera\|gateway)` | `src/agroflow/modules/devices/models.py` línea 51: `DEVICE_TYPES = ("pi", "mcu", "camera", "gateway")`. |
| **H004** | `README.md` "Estructura del repo" | lista de 8 módulos sin `realtime` | añadido `realtime/` en su lugar correcto | `ls src/agroflow/modules/` muestra 10 módulos: `alerts, audit, devices, farms, identity, irrigation, media, realtime, telemetry` (más `__init__.py`). |
| **H005** | `README.md` §"Verificar que todo quedó bien" | `Tablas creadas (16: 15 dominio + alembic_version)` y `la última devuelve 16` | `Tablas creadas (19: 18 dominio + alembic_version)` y `la última devuelve 19` | `notas-pre-hardware.md §2` confirma 19; migraciones `0001` crean 15 tablas dominio, `0003` añade `device_templates` + `sensor_types` (+2), `0007` añade `provisioned_devices` (+1). 15+2+1 = 18 dominio + `alembic_version` = 19. |
| **H031** | `docs/fly-deploy-plan.md` líneas 381/423/452 y 1547 | `primary_region = "gru"` (×3 en bloques `fly.toml`); checklist "Región primaria (sugerido `gru`)" | `primary_region = "dfw"` (×3); checklist "Región primaria (`dfw` — decidido; ver `deploy/fly/README.md`)" | `grep primary_region deploy/fly/*/fly.toml` → todos `dfw`. La razón está en `deploy/fly/README.md`: `gdl` y `mia` no están disponibles. |
| **H032** | `docs/fly-deploy-plan.md` líneas 184/350/360/367/1061/1126 | `python:3.13`, `python-version: "3.13"`, `python3.13/site-packages` | `python:3.11`, `python-version: "3.11"`, `python3.11/site-packages` | `Dockerfile` real usa `FROM python:3.11-slim`; `pyproject.toml` declara `requires-python = ">=3.11"`. |
| **H033** | `docs/fly-deploy-plan.md` líneas 207/323/577 | `AgroFlow-AI-Backend` (nombre y path Windows) | `Backend-AgroFlow` | El working folder real es `C:\GITHUB\Backend-AgroFlow`. |

**Sobre el commit final:** los Edit aplicados desde el sandbox quedan
en el working tree del repo en disco pero, debido a un
`.git/index.lock` huérfano persistente en el filesystem Windows (no
borrable desde Linux por permisos), `git status`/`git diff` no
detectan los cambios `.md` desde el sandbox. La verificación con
`grep` directo a los archivos confirma que **los cambios sí están
escritos en disco**. Para cerrar la rama:

1. Eliminar manualmente `C:\GITHUB\Backend-AgroFlow\.git\index.lock`.
2. `git add` explícito de los archivos `.md` modificados.
3. `git commit -m "chore(docs): apply audit findings 2026-05"`.
4. Revisar el `git diff --stat` antes de mergear.

---

## 4. Cambios diferidos (`needs_review`)

22 hallazgos no aplicados, con propuesta concreta para revisión humana.

### 4.1 README.md

| id | sección | problema | propuesta |
|---|---|---|---|
| H001 | líneas 8–10 (blockquote inicial) | Dice "esta primera entrega contiene sólo la base de datos… La API FastAPI llega en la siguiente entrega". Realidad: API completa con 10 módulos, lifespan, MQTT subscriber+publisher, scheduler, /metrics, etc. | Reescribir el blockquote para reflejar el estado real (entrega de funcionalidad completa MVP). Riesgo de cambiar voz/sentido → revisión humana. |
| H002 | "Estructura del repo" línea 41 | Muestra `0001_initial_schema.py` como único archivo en `alembic/versions/`. Realidad: 11 archivos. | Decidir si la estructura del README muestra "estado inicial" (didáctico) o "estado real". Si real, listar `0001`..`0011`. |
| H003 | "Estructura del repo" línea 46 | Menciona `scripts/bootstrap.sh` que no existe. | Confirmar si se planeaba crear o eliminar la mención. |
| H006 | "Aplicar las migraciones" línea 178 | Dice "Esperas la línea `Running upgrade -> 0001_initial_schema, initial schema`". Realidad: ahora se ejecutan 11 migraciones, no 1. | Reescribir explicación o quitar la línea concreta esperada. |
| H007 | "Esquema de la base de datos" tabla líneas 366–386 | Lista 15 tablas dominio + continuous aggregate; faltan `device_templates`, `sensor_types`, `provisioned_devices`. | Añadir tres filas a la tabla. Decisión de scope: ¿extender a todos los catálogos? |
| H008 | "Roadmap inmediato" líneas 397–410 | 9 hitos listados como pendientes; los 9 están implementados. | Cambiar a "Hitos completados (MVP)" o convertir en CHANGELOG. Reestructuración de sección → humano. |

### 4.2 backend-blueprint.md

| id | sección | problema | propuesta |
|---|---|---|---|
| H015 | §4 línea 200 | Stack indica "python-jose + passlib[bcrypt]". Realidad: `pyjwt[crypto] + argon2-cffi` (ver `pyproject.toml`). | Reemplazar fila de la tabla. Es un cambio de elección técnica documentada → humano debe confirmar narrativa. |
| H016 | §4 deps mínimas líneas 227–228 | Bloque `pyproject.toml` ejemplo muestra `python-jose[cryptography]>=3.3` y `passlib[bcrypt]>=1.7`. | Sustituir por `pyjwt[crypto]>=2.8` y `argon2-cffi>=23.1` (cambio mecánico pero está dentro de un ejemplo, podría afectar el sentido de §10.1). |
| H017 | §6.3 línea 415 + §8.2 línea 635 | Menciona `POST /v1/devices/register` como endpoint de alta. Realidad: el endpoint canónico real es `POST /v1/devices/claim` (ver `src/agroflow/modules/devices/provisioning_router.py`). | Decidir nomenclatura final: ¿`/register`, `/claim`, ambos? La discusión está implícita en `data-model-spec.md §9`. |
| H019 | §10.1 línea 836 | Justifica "bcrypt en password_hash". Realidad: Argon2id (ver `core/security.py`). | Cambiar mención (1 línea). Es decisión técnica documentada → humano. |
| H020 | §19.3 línea 1314 | "Documento markdown `MQTT_CONTRACT.md` en este repo con la jerarquía de topics". Realidad: no existe `MQTT_CONTRACT.md`. | Crear el archivo (fuera de scope esta pasada) o marcar como pendiente en `§23`. |
| H021 | §19.3 línea 1349 | Menciona `CHANGELOG.md`. Realidad: no existe. | Igual a H020. |
| H022 | §23 TODOs | Varios items marcados `[ ]` ya resueltos: definir `crop_type` como texto libre (resuelto, README §"Decisiones técnicas"), `UUID v7 vs v4` (resuelto: v7, ver `core/ids.py`), política de soft-delete (resuelto parcialmente: orgs/fields/zones/rules tienen `SoftDeleteMixin`). | Marcar como `[x]` los resueltos con referencia al código. Trabajo de curaduría → humano. |

### 4.3 data-model-spec.md

| id | sección | problema | propuesta |
|---|---|---|---|
| — | header líneas 10–12 | Ya declara explícitamente que `§12 está sustituido por frontend-alignment.md §13`. **OK** (autodepreciado). | Mantener. |
| (NR1) | §11.1 "Tablas nuevas" | Lista `provisioning_lots` (0004), `harvest_cycles` (0008), `harvests` (0008), `camera_streams` (0009), `user_preferences` (0010). Realidad: ninguna de esas migraciones existe en el repo. El plan real ejecutado fue `0007=provisioned_devices`, `0008=command_cancelled`, `0009=continuous_aggregates`, `0010=mqtt_password_hash`, `0011=cmd_cancel_sensor_idem`. | Actualizar la tabla §11.1 con el plan real o redirigir al `frontend-alignment.md §13`. Decisión: ¿este doc se vuelve documento histórico o se mantiene como roadmap futuro? |

### 4.4 hardware-spec.md

| id | sección | problema | propuesta |
|---|---|---|---|
| H026 | §7.2 líneas 666–667 | Dice "`src/agroflow/modules/telemetry/subscriber.py` (a crearse según el roadmap del README)". Realidad: `subscriber.py` existe e implementa todo lo descrito. | Quitar el paréntesis "(a crearse…)" y describir como ya implementado. |
| H027 | §7.6 línea 728 | Dice "El endpoint que el README marca como 'siguiente entrega'" refiriéndose a `/v1/devices/register`. Realidad: el endpoint existe (`/v1/devices/claim`). | Reescribir el preámbulo de §7.6. |

### 4.5 frontend-alignment.md

| id | sección | problema | propuesta |
|---|---|---|---|
| H030 | §13 plan de migraciones | Lista 0002..0012 con contenido específico (zone_richer_fields=0007, harvest=0008, camera_streams=0009, user_pref=0010, agronomist=0011, severity=0012). Realidad: las migraciones reales son distintas (mqtt_password_hash=0010, cmd_cancel=0011, etc.). | Actualizar el plan a la realidad. Es **cross-document policy** (la tabla es source of truth para taxonomía) → humano decide qué prevalece. |

### 4.6 auditoria-2026-05.md

| id | sección | problema | propuesta |
|---|---|---|---|
| H014 | §3 "GAPS funcionales" | Lista §3.4, §3.5, §3.6, §3.7 como faltantes. La adenda del 2026-05-23 al final del doc ya aclara que "los 4 endpoints ya existían". Hay redundancia/contradicción interna. | Reestructurar §3 marcando cada gap como `✅ resuelto en Día 5` o moviendo la adenda dentro de §3. Reescritura → humano. |

### 4.7 fly-deploy-plan.md

| id | sección | problema | propuesta |
|---|---|---|---|
| (NR2) | §6.6/§3 glosario/§9 escenarios y línea 1396/1468 | Hay 5 menciones residuales a `gru` (glosario, tabla de regiones, "decisión por defecto", default param del script de bootstrap, escenario "gru down"). Las dejé porque están en bloques didácticos/explicativos, no en `fly.toml`. | Decidir si el documento sigue siendo agnóstico de región (con ejemplos `gru`) o se alinea 100% con `dfw`. |

### 4.8 Otros (cross-document)

| id | tema | observación |
|---|---|---|
| H034 | Documentación faltante | No existen `MQTT_CONTRACT.md` (referenciado en blueprint §19.3) ni `CHANGELOG.md` (referenciado en blueprint §20.3). Ver §8 abajo. |
| H035 | Variables de entorno no documentadas | `.env.example` no incluye `REDIS_URL`, `CACHE_DEFAULT_TTL_S`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`, `DB_POOL_RECYCLE_S`, `DB_ECHO`, `MQTT_TLS_ENABLED`, `MQTT_TLS_CA_PATH`, `MQTT_TLS_INSECURE`. Sí están en `config.py` con defaults. Decidir si `.env.example` debe enumerar todo (más documentado) o solo lo esencial (más conciso). |

---

## 5. Consistencia inter-documento

Comparación de 8 conceptos clave a través de los docs:

| Concepto | Fuente canónica | Estado de alineación |
|---|---|---|
| `DEVICE_TYPES` | `src/agroflow/modules/devices/models.py` → `("pi","mcu","camera","gateway")` | ✅ Tras H018 (auto_fix), `backend-blueprint.md §7.1` ya coincide. `hardware-spec.md §5` y `data-model-spec.md §4` ya coincidían. |
| `DEVICE_ROLES` | mismo → `("camera","sensors","irrigation","automation","backup","multipurpose")` | ✅ Coincide en `backend-blueprint`, `hardware-spec §5`, `data-model-spec`, `frontend-alignment §6`, `firmware-pi5-design §4.4` con la nota explícita sobre `gateway` informal. |
| `DEVICE_TRANSPORTS` | mismo → `("wifi","lora","ethernet","ble")` | ✅ Coincide. |
| `AlertSeverity` | `src/agroflow/modules/alerts/schemas.py` → `Literal["low","med","high","critical"]` | ⚠️ Divergencia: el código real usa `low|med|high|critical` (legacy del blueprint); `frontend-alignment.md §4.1` declara `info|warning|critical` como decisión adoptada con mapeo bidireccional documentado. Esto requiere migración (`0012_alert_severity_align` listada en frontend-alignment §13 pero no implementada). Decisión de producto. |
| `AlertCategory` | `frontend-alignment §4.2` → `sensor|irrigation|camera|system` | ⚠️ El código real (`alerts/models.py`) define `category` como `String(64)` libre; en `alerts/engine.py` el valor se infiere del spec de la rule sin enum. La taxonomía del frontend no está enforced en backend. |
| Tópicos MQTT | `backend-blueprint.md §9.1` | ✅ Coincide entre blueprint, `hardware-spec §6.1`, `data-model-spec §7`, `firmware-pi5-design §6.1`, `lora-bridge-design §4.3`, `vision-agent-design §9.1`. |
| Estructura jerárquica `agroflow/<orgId>/<fieldId>/<zoneId>/<sensorId>/reading` | misma | ✅ Coincide en todos los docs. UUIDs sin guiones (32 hex) — coincide. |
| Plantilla `pi5-4gb` y catálogo `device_templates` | `notas-pre-hardware §3.1` (DB real) | ✅ Las 8 templates presets coinciden con `frontend-alignment §7`, `data-model-spec §4`. La DB tiene 2 extras (`pi-ai-cam-imx500`, `xiao-esp32c3-relay`) ya listadas. |

---

## 6. Cobertura código vs docs

Para cada módulo del backend, su estado de documentación.

| Módulo (`src/agroflow/modules/`) | Endpoints | Documentado en | Estado |
|---|---|---|---|
| `identity` | `/v1/auth/{login,refresh,logout,register,password-reset}`, `/v1/me` (GET, PATCH) | `backend-blueprint §6.1, §8.2`, `frontend-alignment §10.1` | ✅ |
| `farms` | `/v1/farms/*`, `/v1/farms/{id}/zones/*`, `/v1/zones/{id}/dashboard` | `backend-blueprint §6.2`, `frontend-alignment §10.2` | ✅ (dashboard añadido posterior a blueprint pero ya documentado en data-model y frontend-alignment) |
| `devices` | `/v1/devices/*` + actuator + provisioning + claim + admin (último no incluido en main.py) | `backend-blueprint §6.3, §8.2`, `frontend-alignment §10.3`, `data-model-spec §4–6` | ⚠️ `admin_router` (`GET /v1/admin/mqtt-passwords-file`) **NO está incluido en `app.include_router()` en main.py**. Funcional pero "dark" — no documentado en blueprint y no expuesto. Verificar en próximo PR. |
| `telemetry` | `/v1/telemetry/{history,latest}`, subscriber MQTT en lifespan | `backend-blueprint §6.4, §8.2`, `frontend-alignment §10.4` | ✅ |
| `irrigation` | `commands/*` + `alert-rules/*` + `irrigation-rules/*` + `ack_service` | `backend-blueprint §6.5, §8.2`, `frontend-alignment §10.5, §10.6` | ✅ |
| `alerts` | `/v1/alerts/{id}/{ack,resolve,snooze,reopen}`, engine | `backend-blueprint §6.6, §11`, `frontend-alignment §10.5` | ✅ |
| `media` | sólo modelo `media_assets`, sin router | `backend-blueprint §6.7` (marcado v1) | ✅ (stub intencional) |
| `audit` | `/v1/audit-logs` | `backend-blueprint §12, §6.8` | ✅ |
| `realtime` | sin endpoints, publisher MQTT a `agroflow/<org>/events/<entity>` | `frontend-alignment §11`, `auditoria-2026-05 §1` | ✅ Añadido a `README.md` por H004. |

---

## 7. TODOs declarados ya resueltos

Lista para que humano decida si "cierra" los TODOs (cambiar `[ ]` a `[x]`).

| Documento | TODO | Estado real | Acción sugerida |
|---|---|---|---|
| `backend-blueprint.md §23` | `[ ] Cultivo y nº de zonas piloto.` | Sin información — sigue abierto | Mantener `[ ]`. |
| `backend-blueprint.md §23` | `[ ] Definir crop_type (enum vs free text).` | **Resuelto**: texto libre con validación Pydantic. Confirmado en `README.md` "Decisiones técnicas". | Cambiar a `[x]`. |
| `backend-blueprint.md §23` | `[ ] Plan de migración de ID: UUID v7 vs v4.` | **Resuelto**: UUID v7 con `uuid-utils`. Ver `core/ids.py`. | Cambiar a `[x]`. |
| `backend-blueprint.md §23` | `[ ] Política de soft-delete explícita en cada entidad.` | **Resuelto parcialmente**: `SoftDeleteMixin` aplicado a `organizations`, `farms`, `zones`, `rules`. | Cambiar a `[x]` con nota. |
| `backend-blueprint.md §23` | `[ ] Política exacta de rate limiting (por usuario, por IP).` | **Resuelto parcialmente**: `rate_limit("device_rotate_credentials", 3, 300)` en `devices/router.py`, similar en `identity/router.py`. | Cambiar a `[~]` o nota. |
| `backend-blueprint.md §23` | `[ ] Idempotencia de comandos.` | **Resuelto**: `idempotency_key` en `commands` y en `sensors` (migración `0011`). | Cambiar a `[x]`. |
| `notas-pre-hardware.md §4` | "`provisioning_batches` — no existe. Decidir si el flujo lo necesita". | Sigue abierto, no bloqueante. | Mantener. |
| `firmware-pi5-design.md §13` | 7 ítems "validar con hardware real". | Sigue abierto, esperando hardware. | Mantener. |
| `firmware-pi5-design.md §6.1 [^hb-cadence]` | "Discrepancia: blueprint §19.2 dice 30s pero data-model §7.5 dice 1/min". | Sigue abierto; resolución pendiente. | Levantar como hallazgo en revisión cross-doc. |

---

## 8. Documentación faltante recomendada

Archivos que la documentación existente referencia pero que no existen
en el repo. **No se crean en esta pasada** (estrictamente fuera de
scope según decisión del usuario: "Solo el reporte y entregables").

| Archivo recomendado | Mencionado en | Propósito |
|---|---|---|
| `MQTT_CONTRACT.md` (raíz o `docs/`) | `backend-blueprint.md §19.3` | Contrato canónico de tópicos MQTT — hoy disperso entre 4 docs. Extraer a una sola fuente reduce el riesgo de divergencia. |
| `CHANGELOG.md` (raíz) | `backend-blueprint.md §20.3` | Cambios incompatibles del contrato versionados. Útil para frontend y firmware. |
| `docs/fly-mqtt-tls.md` | `fly-deploy-plan.md §13.2` | Plan para activar TLS MQTT en producción. |
| `docs/e2e-fase-5.md` | `fly-deploy-plan.md §9.3` ("a generar") | Suite de tests E2E reutilizable. |
| `src/agroflow/modules/<mod>/README.md` (×10) | `backend-blueprint.md §20.3` ("Cada módulo lleva un README.md corto") | READMEs por módulo explicando responsabilidad y contratos. Hoy no existen para ningún módulo. |

---

## 9. Metodología y limitaciones

### 9.1 Qué comandos se ejecutaron

```
find . -name "*.md" -not -path "./.venv*" -not -path "./.git/*"          # inventario
git log --oneline -5                                                       # historia reciente
ls alembic/versions/                                                       # migraciones reales
grep -E "create_table" alembic/versions/*.py                              # tablas creadas
grep -rE "(DEVICE_TYPES|DEVICE_ROLES|DEVICE_TRANSPORTS|ACTUATOR_STATES)" src/  # constantes
grep -rE "@.*router\.(get|post|put|patch|delete)" src/agroflow/modules/   # endpoints
cat src/agroflow/main.py                                                   # routers incluidos
cat pyproject.toml                                                         # deps reales
cat .env.example                                                           # vars documentadas
cat src/agroflow/config.py                                                 # vars en código
grep primary_region deploy/fly/*/fly.toml                                 # región real
head Dockerfile                                                            # versión Python real
ls docs/                                                                   # validación de paths
```

### 9.2 Qué quedó como "no verificable" desde el sandbox

- **Base de datos en vivo.** `docker compose ps` y `psql` no son accesibles
  desde el sandbox Linux (Docker corre en el host Windows). En su lugar,
  se infirió la verdad desde las migraciones (deterministas) y el estado
  reportado por `notas-pre-hardware.md §1–3` (que sí tuvo acceso a la DB
  cuando se escribió, 2026-05-23). Riesgo: si la DB del usuario difiere
  del estado de migraciones aplicadas, hay divergencia silenciosa. **Mitigación:**
  el usuario puede correr `python -m alembic current` y `psql -c "\dt"`
  localmente para validar.
- **Suite de tests.** No se ejecutó `pytest`. La cobertura declarada en
  `auditoria-2026-05.md §1` ("~70%") no se verificó.
- **Comportamiento runtime.** Endpoints documentados existen como código
  pero no se verificó que respondan correctamente bajo carga.

### 9.3 Sesgos conocidos

- **Preferencia por conservar.** Ante la duda, defer (regla de oro del
  prompt). Esto sesga hacia un volumen alto de `needs_review` (22 vs 13
  aplicados). Es intencional: prefiero diferir 20 fixes legítimos a
  aplicar 1 fix incorrecto.
- **Lectura sin renderizado.** Los docs se leyeron como texto plano, no
  como Markdown renderizado. Posibles problemas de presentación (tablas
  rotas, escapes de pipe `|` mal hechos) que el renderizado revelaría no
  se capturaron salvo donde la sintaxis claramente está rota.
- **Documentos largos paginados.** `firmware-pi5-design.md` (1581 líneas)
  y `backend-blueprint.md` (1482 líneas) y `data-model-spec.md` (1180
  líneas) se leyeron en chunks. Posible que afirmaciones cruzadas entre
  chunks distantes hayan pasado desapercibidas. Mitigación: la
  verificación contra código capturó los hallazgos más críticos
  (constantes, endpoints, conteos).
- **`frontend-context.md` no auditado.** Es read-only por política
  (`frontend-alignment.md §14.4`). No se buscaron discrepancias dentro
  de él. Cualquier desfase entre `frontend-context.md` y la realidad
  del frontend es responsabilidad del equipo del frontend.

### 9.4 Honestidad del veredicto

La documentación está en general saludable, **pero**:

- `README.md` necesita una pasada estructural (más allá de los dos
  auto_fix aplicados) porque está construido sobre el supuesto "primera
  entrega = solo DB". Hoy la primera entrega es todo el MVP.
- `fly-deploy-plan.md` tiene fecha 2026-05-21 y dice versión 2.0, pero
  ya está desfasado en 5 días respecto a la región real (`dfw`) y el
  contenido de `deploy/fly/README.md`. Es probable que el doc se haya
  escrito **antes** de los `fly.toml` reales.
- Las 22 entradas `needs_review` no son todas igual de urgentes. Los
  paths rotos y conteos numéricos ya están corregidos. Lo que queda son
  reescrituras de prosa y decisiones de cómo curar TODOs resueltos —
  trabajo de pulido, no de corrección urgente.

---

**Fin del reporte.**
