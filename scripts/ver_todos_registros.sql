-- =============================================================================
-- AgroFlow - Inspeccion completa de la BD
-- =============================================================================
-- Ejecuta este archivo en PgAdmin (F5) para ver todos los registros de cada
-- tabla. Cada SELECT genera un resultado separado abajo en "Data Output".
--
-- TIP en PgAdmin:
--   - Si solo quieres ver UNA tabla, selecciona con el mouse el SELECT
--     correspondiente y presiona F5: solo ejecuta lo seleccionado.
--   - Para ver el resultado completo de cada tabla en su propia pestaña,
--     ejecuta uno a uno (Query -> Execute / F5).
--
-- Orden: primero un resumen de conteos, luego SELECT * por cada tabla.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 0) RESUMEN: cuantas filas tiene cada tabla
-- -----------------------------------------------------------------------------
SELECT 'organizations'        AS tabla, COUNT(*) AS filas FROM organizations
UNION ALL SELECT 'users',                 COUNT(*) FROM users
UNION ALL SELECT 'sessions',              COUNT(*) FROM sessions
UNION ALL SELECT 'farms',                 COUNT(*) FROM farms
UNION ALL SELECT 'zones',                 COUNT(*) FROM zones
UNION ALL SELECT 'devices',               COUNT(*) FROM devices
UNION ALL SELECT 'sensors',               COUNT(*) FROM sensors
UNION ALL SELECT 'actuators',             COUNT(*) FROM actuators
UNION ALL SELECT 'provisioned_devices',   COUNT(*) FROM provisioned_devices
UNION ALL SELECT 'device_templates',      COUNT(*) FROM device_templates
UNION ALL SELECT 'sensor_types',          COUNT(*) FROM sensor_types
UNION ALL SELECT 'rules',                 COUNT(*) FROM rules
UNION ALL SELECT 'rule_executions',       COUNT(*) FROM rule_executions
UNION ALL SELECT 'commands',              COUNT(*) FROM commands
UNION ALL SELECT 'alerts',                COUNT(*) FROM alerts
UNION ALL SELECT 'audit_log',             COUNT(*) FROM audit_log
UNION ALL SELECT 'media_assets',          COUNT(*) FROM media_assets
UNION ALL SELECT 'telemetry_readings',    COUNT(*) FROM telemetry_readings
ORDER BY tabla;


-- =============================================================================
-- BLOQUE A - Identidad
-- =============================================================================

-- A1) Organizaciones
SELECT * FROM organizations ORDER BY created_at;

-- A2) Usuarios
SELECT * FROM users ORDER BY created_at;

-- A3) Sesiones activas
SELECT * FROM sessions ORDER BY created_at DESC;


-- =============================================================================
-- BLOQUE B - Topologia (fincas y zonas)
-- =============================================================================

-- B1) Fincas
SELECT * FROM farms ORDER BY created_at;

-- B2) Zonas
SELECT * FROM zones ORDER BY created_at;


-- =============================================================================
-- BLOQUE C - Hardware
-- =============================================================================

-- C1) Templates de dispositivos (catalogos + custom)
SELECT * FROM device_templates ORDER BY is_preset DESC, display_name;

-- C2) Tipos de sensores (catalogo canonico)
SELECT * FROM sensor_types ORDER BY metric_key;

-- C3) Dispositivos registrados
SELECT * FROM devices ORDER BY created_at;

-- C4) Sensores
SELECT * FROM sensors ORDER BY created_at;

-- C5) Actuadores
SELECT * FROM actuators ORDER BY created_at;

-- C6) Provisioning pendientes / completados
SELECT * FROM provisioned_devices ORDER BY created_at DESC;


-- =============================================================================
-- BLOQUE D - Reglas de irrigacion y comandos
-- =============================================================================

-- D1) Reglas
SELECT * FROM rules ORDER BY created_at;

-- D2) Ejecuciones de reglas
SELECT * FROM rule_executions ORDER BY ts DESC LIMIT 100;

-- D3) Comandos enviados a dispositivos
SELECT * FROM commands ORDER BY created_at DESC LIMIT 100;


-- =============================================================================
-- BLOQUE E - Alertas, auditoria, media
-- =============================================================================

-- E1) Alertas
SELECT * FROM alerts ORDER BY created_at DESC LIMIT 100;

-- E2) Auditoria (lo mas reciente primero, limitado a 100 filas)
SELECT * FROM audit_log ORDER BY ts DESC LIMIT 100;

-- E3) Media (imagenes / archivos)
SELECT * FROM media_assets ORDER BY created_at DESC LIMIT 100;


-- =============================================================================
-- BLOQUE F - Telemetria (hypertable - puede ser MUY grande)
-- =============================================================================
-- OJO: telemetry_readings puede tener millones de filas. Usamos LIMIT
-- para no colgar PgAdmin. Si quieres ver mas, sube el LIMIT.

-- F1) Ultimas 100 lecturas
SELECT *
FROM telemetry_readings
ORDER BY ts DESC
LIMIT 100;

-- F2) Resumen por sensor: cuantas lecturas y rango de fechas
SELECT
    sensor_id,
    COUNT(*)        AS lecturas,
    MIN(ts)         AS primera,
    MAX(ts)         AS ultima
FROM telemetry_readings
GROUP BY sensor_id
ORDER BY lecturas DESC;


-- =============================================================================
-- BLOQUE G - Metadatos del sistema
-- =============================================================================

-- G1) Version de migraciones aplicadas
SELECT * FROM alembic_version;
