"""Calculo de metricas derivadas (VPD por ahora; GDD en deuda).

VPD (Vapor Pressure Deficit) — diferencia entre la presion de vapor de
saturacion a temperatura T y la presion real del aire. Indicador clave
de estres hidrico en cultivos.

Formula de Tetens (aproximacion estandar para T en [0..40]C):
    es(T) = 0.6108 * exp(17.27*T / (T + 237.3))   [kPa]
    ea = es(T) * (HR/100)                         [kPa]
    VPD = es(T) - ea                              [kPa]

Rango plausible: 0.0 (saturacion) a 5.0 kPa (muy seco). 0 < VPD <
~1.5 kPa es zona optima para la mayoria de cultivos.

GDD (Growing Degree Days) NO se calcula on-write: requiere temperatura
media diaria y base por cultivo. Se hara en batch en Fase 5.
"""

from __future__ import annotations

import math


def derive_vpd(air_temperature_c: float, humidity_pct: float) -> float:
    """Devuelve VPD en kPa. Clamp entre 0.0 y 10.0."""
    if humidity_pct < 0:
        humidity_pct = 0.0
    if humidity_pct > 100:
        humidity_pct = 100.0
    es = 0.6108 * math.exp((17.27 * air_temperature_c) / (air_temperature_c + 237.3))
    ea = es * (humidity_pct / 100.0)
    vpd = es - ea
    if vpd < 0:
        vpd = 0.0
    if vpd > 10:
        vpd = 10.0
    return round(vpd, 3)


__all__ = ["derive_vpd"]
