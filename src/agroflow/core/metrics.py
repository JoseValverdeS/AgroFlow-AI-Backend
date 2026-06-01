"""Metricas Prometheus para observabilidad del backend.

Diseno:
- Usamos prometheus_client (libreria stdlib-friendly).
- Counters, Histograms, Gauges definidos a nivel modulo.
- El endpoint `/metrics` expone en formato Prometheus text.
- Los services incrementan contadores en operaciones clave.

Naming convention: `agroflow_<dominio>_<que>_<unidad>`. Total counters
usan sufijo `_total`.

NO incluimos labels con cardinalidad alta (e.g. org_id, device_id) para
mantener la cardinalidad bajo control en Prometheus. Si necesitas drill-
down por tenant, usar los logs estructurados.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

# Registry propio para evitar conflictos con default_registry en tests.
REGISTRY = CollectorRegistry()


# ============================================================ HTTP

http_requests_total = Counter(
    "agroflow_http_requests_total",
    "Total de requests HTTP procesados.",
    ["method", "path_template", "status"],
    registry=REGISTRY,
)

http_request_duration_seconds = Histogram(
    "agroflow_http_request_duration_seconds",
    "Latencia de requests HTTP en segundos.",
    ["method", "path_template"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=REGISTRY,
)


# ============================================================ MQTT / TELEMETRY

mqtt_messages_processed_total = Counter(
    "agroflow_mqtt_messages_processed_total",
    "Mensajes MQTT recibidos y procesados.",
    ["topic_kind", "outcome"],  # topic_kind: reading|state|heartbeat; outcome: ok|invalid|unknown_sensor
    registry=REGISTRY,
)

telemetry_readings_persisted_total = Counter(
    "agroflow_telemetry_readings_persisted_total",
    "Lecturas insertadas a telemetry_readings.",
    ["sensor_type"],
    registry=REGISTRY,
)


# ============================================================ ALERTS

alerts_created_total = Counter(
    "agroflow_alerts_created_total",
    "Alertas nuevas creadas por el motor.",
    ["severity"],
    registry=REGISTRY,
)

alerts_state_transitions_total = Counter(
    "agroflow_alerts_state_transitions_total",
    "Transiciones de estado de alertas.",
    ["from_state", "to_state"],
    registry=REGISTRY,
)


# ============================================================ COMMANDS

commands_total = Counter(
    "agroflow_commands_total",
    "Comandos a actuators por estado final.",
    ["status"],  # queued | dispatched | ack | failed | expired
    registry=REGISTRY,
)


# ============================================================ AUTH

auth_events_total = Counter(
    "agroflow_auth_events_total",
    "Eventos de autenticacion.",
    ["event"],  # login_ok | login_failed | register | refresh | logout
    registry=REGISTRY,
)


# ============================================================ SCHEDULER / SUBSCRIBER STATE

mqtt_subscriber_connected = Gauge(
    "agroflow_mqtt_subscriber_connected",
    "1 si el subscriber MQTT esta conectado, 0 si no.",
    registry=REGISTRY,
)

mqtt_publisher_connected = Gauge(
    "agroflow_mqtt_publisher_connected",
    "1 si el publisher MQTT esta conectado, 0 si no.",
    registry=REGISTRY,
)


__all__ = [
    "REGISTRY",
    "alerts_created_total",
    "alerts_state_transitions_total",
    "auth_events_total",
    "commands_total",
    "http_request_duration_seconds",
    "http_requests_total",
    "mqtt_messages_processed_total",
    "mqtt_publisher_connected",
    "mqtt_subscriber_connected",
    "telemetry_readings_persisted_total",
]
