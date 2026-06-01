"""Tests del calculo de VPD."""

from __future__ import annotations

import pytest

from agroflow.modules.telemetry.derivations import derive_vpd


@pytest.mark.parametrize(
    "t,hr,expected_range",
    [
        # Zona optima: 20C, 60% HR -> ~0.93 kPa
        (20.0, 60.0, (0.85, 1.05)),
        # Caluroso seco: 30C, 30% HR -> alto (~2.97 kPa)
        (30.0, 30.0, (2.80, 3.10)),
        # Saturado: 100% HR -> VPD = 0
        (25.0, 100.0, (0.0, 0.001)),
        # 0C, 50% HR -> bajo (~0.3 kPa)
        (0.0, 50.0, (0.25, 0.35)),
    ],
)
def test_derive_vpd_known_values(
    t: float, hr: float, expected_range: tuple[float, float]
) -> None:
    vpd = derive_vpd(t, hr)
    lo, hi = expected_range
    assert lo <= vpd <= hi, f"VPD({t},{hr})={vpd} fuera de [{lo},{hi}]"


def test_derive_vpd_clamps_hr_negative() -> None:
    vpd = derive_vpd(25.0, -10.0)
    # Debe tratarlo como 0% -> VPD = es(25)
    assert vpd > 3.0


def test_derive_vpd_clamps_hr_over_100() -> None:
    vpd = derive_vpd(25.0, 120.0)
    # Debe tratarlo como 100% -> 0.0
    assert vpd == 0.0
