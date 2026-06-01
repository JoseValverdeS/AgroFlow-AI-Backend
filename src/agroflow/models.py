"""Re-export de todos los modelos ORM del backend.

Importar este módulo desde `alembic/env.py` para que `Base.metadata` contenga
TODAS las tablas. Mantener este archivo como única fuente de import.
"""

from __future__ import annotations

# Alerts
from agroflow.modules.alerts.models import Alert

# Audit
from agroflow.modules.audit.models import AuditLog

# Devices (incluye catalogos: DeviceTemplate, SensorType)
from agroflow.modules.devices.models import (
    Actuator,
    Device,
    DeviceTemplate,
    Sensor,
    SensorType,
)
from agroflow.modules.devices.provisioning_models import ProvisionedDevice

# Farms
from agroflow.modules.farms.models import (
    Farm,
    Zone,
)

# Identity
from agroflow.modules.identity.models import (
    Organization,
    Session,
    User,
)

# Irrigation
from agroflow.modules.irrigation.models import (
    Command,
    Rule,
    RuleExecution,
)

# Media (v1)
from agroflow.modules.media.models import MediaAsset

# Telemetry
from agroflow.modules.telemetry.models import TelemetryReading

__all__ = [
    "Actuator",
    "Alert",
    "AuditLog",
    "Command",
    "Device",
    "DeviceTemplate",
    "Farm",
    "ProvisionedDevice",
    "MediaAsset",
    "Organization",
    "Rule",
    "RuleExecution",
    "Sensor",
    "SensorType",
    "Session",
    "TelemetryReading",
    "User",
    "Zone",
]
