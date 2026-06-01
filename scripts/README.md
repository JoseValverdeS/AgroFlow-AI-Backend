# scripts/

## `seed_datos_prueba.sql` — datos operativos de prueba (idempotente)

Deja listos los datos mínimos para probar el **flujo de claim** end-to-end:

| Recurso | Valor |
|---|---|
| Organización | `Demo AgroFlow` |
| Usuario (admin) | `demo@agroflow.dev` / `DemoClaim2026!` |
| Finca | `Finca Demo` |
| Zona | `Zona Demo` |
| Claim code | `DEMO-CLAIM-001` (status `available`) |

### Principios de diseño

- **No toca catálogos.** `sensor_types` y `device_templates` los siembra la
  migración `0003_catalogs`, que es la **única fuente de verdad**. El script no
  inserta, modifica ni trunca catálogos y **no hardcodea sus UUIDs**: el
  `template_id` del provisioned device se resuelve por lookup
  (`vendor='Raspberry Pi' AND model_code='pi5-4gb'`).
- **Idempotente.** Corre N veces sin duplicar ni fallar (`ON CONFLICT DO NOTHING`
  sobre claves únicas; `WHERE NOT EXISTS` en `farms`/`zones`, que no tienen
  constraint único). Todo en una sola transacción.
- **Solo datos operativos.** No crea device/sensores/reglas/telemetría: el
  propio flujo de claim crea el device y sus sensores a partir del
  `sensor_blueprint` del template.

> **Por qué `demo@agroflow.dev` y no `.local`:** el login valida el email con
> Pydantic `EmailStr` (email-validator), que **rechaza `.local`** por ser un TLD
> reservado/special-use → un usuario con `.local` nunca podría autenticarse
> (login devuelve 422). `.dev` pasa la validación.

### Requisitos previos

```powershell
# Esquema + catálogos (incluye 0003):
$env:DATABASE_URL="postgresql+asyncpg://agroflow:changeme-strong@localhost:5432/agroflow"
python -m alembic upgrade head
```

### Ejecutar el seed

```powershell
# Vía el contenedor de la DB (compose):
docker compose exec -T timescaledb psql -U agroflow -d agroflow -v ON_ERROR_STOP=1 `
  < scripts/seed_datos_prueba.sql
```

El script imprime al final el claim code, el template resuelto y el `zone_id`
para usar en el claim.

### Regenerar el hash de password

```powershell
python -c "from agroflow.core.security import hash_password; print(hash_password('DemoClaim2026!'))"
# Pega el resultado en el INSERT de `users` dentro del .sql
```

### Probar el flujo de claim end-to-end

```powershell
# 1) Login
$login = Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/auth/login -Method POST `
  -ContentType application/json `
  -Body (@{ email='demo@agroflow.dev'; password='DemoClaim2026!' } | ConvertTo-Json)

# 2) zone_id (lo imprime el seed, o consúltalo)
$zoneId = (docker compose exec -T timescaledb psql -U agroflow -d agroflow -t -A `
  -c "SELECT z.id FROM zones z JOIN farms f ON f.id=z.farm_id JOIN organizations o ON o.id=f.org_id WHERE o.name='Demo AgroFlow' AND z.name='Zona Demo';").Trim()

# 3) Claim
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/devices/claim -Method POST `
  -ContentType application/json -Headers @{ Authorization = "Bearer $($login.accessToken)" } `
  -Body (@{ claim_code='DEMO-CLAIM-001'; zone_id=$zoneId } | ConvertTo-Json)
```

Respuesta esperada: **201** con `device.id`, `mqttUsername`, `mqttPassword` y la
lista de `sensors` derivados del template (`cpu_temp`, `cpu_load`, `mem_free`,
`disk_free` para el `pi5-4gb`).

### Re-probar el claim (resetear el código a `available`)

El claim consume el código (`available` → `claimed`). Re-correr el seed **no** lo
resetea (es idempotente, `DO NOTHING`). Para volver a probar:

```sql
-- Desvincula y reabre el claim code, y borra el device de prueba creado:
UPDATE provisioned_devices
   SET status='available', device_id=NULL, claimed_by_user_id=NULL,
       claimed_by_org_id=NULL, claimed_at=NULL
 WHERE claim_code='DEMO-CLAIM-001';

DELETE FROM devices WHERE serial='claim-democlaim001';  -- borra sensores en cascada
```
