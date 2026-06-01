TRUNCATE TABLE
  telemetry_readings,
  rule_executions, commands, rules,
  alerts, audit_log, media_assets,
  sensors, actuators, provisioned_devices, devices,
  zones, farms,
  sessions, users, organizations,
  device_templates, sensor_types
RESTART IDENTITY CASCADE;