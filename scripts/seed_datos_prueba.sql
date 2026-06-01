-- =============================================================================
-- AgroFlow - SEED de DATOS OPERATIVOS de prueba (idempotente)
-- =============================================================================
-- Proposito:
--   Dejar listos los datos minimos para probar el FLUJO DE CLAIM end-to-end:
--     login -> POST /v1/devices/claim -> device + sensores creados.
--
-- Crea (y SOLO crea) datos operativos:
--   - 1 organization  : "Demo AgroFlow"
--   - 1 user (admin)   : demo@agroflow.dev  /  password: DemoClaim2026!
--   - 1 farm           : "Finca Demo"
--   - 1 zone           : "Zona Demo" (cultivo tomate)
--   - 1 provisioned_device : claim_code = 'DEMO-CLAIM-001' (status available)
--
-- NO toca catalogos:
--   * sensor_types y device_templates son sembrados por la migracion
--     0003_catalogs, que es la UNICA fuente de verdad. Este script NO los
--     inserta, modifica ni trunca, y NO hardcodea sus UUIDs: el template del
--     provisioned_device se resuelve por lookup (vendor + model_code).
--
-- Idempotente:
--   * Se puede correr N veces sin duplicar ni fallar (ON CONFLICT DO NOTHING /
--     WHERE NOT EXISTS sobre claves naturales). Corre en una sola transaccion.
--
-- Requisitos previos:
--   * Esquema aplicado: `alembic upgrade head` (incluye los catalogos de 0003).
--
-- Uso:
--   docker compose exec -T timescaledb psql -U agroflow -d agroflow \
--     -f /dev/stdin < scripts/seed_datos_prueba.sql
--   -- o desde un psql local apuntando a la DB:
--   psql "$DATABASE_URL_SYNC" -f scripts/seed_datos_prueba.sql
--
-- Regenerar el hash de password (si cambias la contrasena):
--   python -c "from agroflow.core.security import hash_password; \
--              print(hash_password('DemoClaim2026!'))"
--   ...y pega el resultado en el INSERT de `users` mas abajo.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 0) Verificacion previa: el catalogo pi5-4gb DEBE existir (lo siembra 0003).
--    Si no esta, abortamos con un mensaje claro (en vez de fallar opaco luego).
-- -----------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM device_templates
    WHERE vendor = 'Raspberry Pi' AND model_code = 'pi5-4gb'
  ) THEN
    RAISE EXCEPTION
      'Catalogo incompleto: falta el template Raspberry Pi/pi5-4gb. '
      'Corre `alembic upgrade head` antes de este seed.';
  END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 1) Organizacion  ("Demo AgroFlow")
--    Clave natural: organizations.name (uq_organizations_name).
-- -----------------------------------------------------------------------------
INSERT INTO organizations (id, name, timezone)
VALUES (gen_random_uuid(), 'Demo AgroFlow', 'America/Costa_Rica')
ON CONFLICT (name) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 2) Usuario admin  (login: demo@agroflow.dev / DemoClaim2026!)
--    Clave natural: (org_id, email) (uq_users_org_id_email).
--    El hash es Argon2id (core.security.hash_password). Ver cabecera para
--    regenerarlo.
--    NOTA: se usa el TLD `.dev` (no `.local`) a proposito: el schema de login
--    valida el email con Pydantic `EmailStr` (email-validator), que RECHAZA
--    `.local` por ser un TLD reservado/special-use. Un usuario con `.local`
--    no podria autenticarse nunca (login devuelve 422). `.dev` pasa la
--    validacion y es consistente con la convencion del repo.
-- -----------------------------------------------------------------------------
INSERT INTO users (id, org_id, email, password_hash, role, status, full_name)
SELECT
  gen_random_uuid(),
  o.id,
  'demo@agroflow.dev',
  '$argon2id$v=19$m=65536,t=3,p=4$jz39rlV/UoJrn03OCvaVOA$6ocJj5RlFgBgx54kxrW+5Nlt74PPv8KqCKvIdi4MfP0',
  'admin',
  'active',
  'Demo Admin'
FROM organizations o
WHERE o.name = 'Demo AgroFlow'
ON CONFLICT (org_id, email) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 3) Finca  ("Finca Demo")
--    `farms` no tiene constraint unico -> idempotencia por WHERE NOT EXISTS
--    sobre (org_id, name).
-- -----------------------------------------------------------------------------
INSERT INTO farms (id, org_id, name, location_lat, location_lon, area_m2, notes)
SELECT
  gen_random_uuid(),
  o.id,
  'Finca Demo',
  9.9281, -84.0907, 15000.0,
  'Finca demo para pruebas de claim'
FROM organizations o
WHERE o.name = 'Demo AgroFlow'
  AND NOT EXISTS (
    SELECT 1 FROM farms f
    WHERE f.org_id = o.id AND f.name = 'Finca Demo'
  );

-- -----------------------------------------------------------------------------
-- 4) Zona  ("Zona Demo") asociada a la finca de la org demo.
--    `zones` no tiene constraint unico -> WHERE NOT EXISTS sobre (farm_id, name).
-- -----------------------------------------------------------------------------
INSERT INTO zones (
  id, farm_id, name, crop_type, crop_variety, area_m2, plant_count, status, notes
)
SELECT
  gen_random_uuid(),
  f.id,
  'Zona Demo',
  'tomate', 'cherry', 500.0, 120, 'growing',
  'Zona demo para reclamar el dispositivo'
FROM farms f
JOIN organizations o ON o.id = f.org_id
WHERE o.name = 'Demo AgroFlow'
  AND f.name = 'Finca Demo'
  AND NOT EXISTS (
    SELECT 1 FROM zones z
    WHERE z.farm_id = f.id AND z.name = 'Zona Demo'
  );

-- -----------------------------------------------------------------------------
-- 5) Provisioned device  (codigo QR aun sin reclamar)
--    claim_code = 'DEMO-CLAIM-001', status = 'available'.
--    template_id se RESUELVE por lookup (jamas hardcodeado).
--    Clave natural: provisioned_devices.claim_code (uq_provisioned_devices_claim_code).
-- -----------------------------------------------------------------------------
INSERT INTO provisioned_devices (id, claim_code, template_id, batch_id, status)
SELECT
  gen_random_uuid(),
  'DEMO-CLAIM-001',
  t.id,
  gen_random_uuid(),   -- batch logico para este seed (NOT NULL, sin tabla propia)
  'available'
FROM device_templates t
WHERE t.vendor = 'Raspberry Pi' AND t.model_code = 'pi5-4gb'
LIMIT 1
ON CONFLICT (claim_code) DO NOTHING;

COMMIT;

-- =============================================================================
-- VERIFICACION (se imprime al correr el script)
-- =============================================================================
\echo '--- Datos operativos sembrados ---'
SELECT 'organization' AS recurso, name AS detalle FROM organizations WHERE name = 'Demo AgroFlow'
UNION ALL SELECT 'user', email FROM users WHERE email = 'demo@agroflow.dev'
UNION ALL SELECT 'farm', name FROM farms WHERE name = 'Finca Demo'
UNION ALL SELECT 'zone', name FROM zones WHERE name = 'Zona Demo';

\echo '--- Claim code listo + template resuelto ---'
SELECT
  pd.claim_code,
  pd.status,
  pd.template_id,
  dt.vendor || '/' || dt.model_code AS template
FROM provisioned_devices pd
JOIN device_templates dt ON dt.id = pd.template_id
WHERE pd.claim_code = 'DEMO-CLAIM-001';

\echo '--- zone_id para usar en POST /v1/devices/claim ---'
SELECT z.id AS zone_id
FROM zones z
JOIN farms f ON f.id = z.farm_id
JOIN organizations o ON o.id = f.org_id
WHERE o.name = 'Demo AgroFlow' AND z.name = 'Zona Demo';
