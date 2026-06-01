"""Tests unitarios del motor de alertas (sin DB)."""

from __future__ import annotations

from agroflow.modules.alerts.engine import _eval_condition


def test_lt_operator() -> None:
    assert _eval_condition(10.0, {"operator": "lt", "threshold": 20}) is True
    assert _eval_condition(20.0, {"operator": "lt", "threshold": 20}) is False
    assert _eval_condition(25.0, {"operator": "lt", "threshold": 20}) is False


def test_gt_operator() -> None:
    assert _eval_condition(25.0, {"operator": "gt", "threshold": 20}) is True
    assert _eval_condition(20.0, {"operator": "gt", "threshold": 20}) is False


def test_lte_gte_operators() -> None:
    assert _eval_condition(20.0, {"operator": "lte", "threshold": 20}) is True
    assert _eval_condition(20.0, {"operator": "gte", "threshold": 20}) is True
    assert _eval_condition(21.0, {"operator": "lte", "threshold": 20}) is False


def test_outside_operator() -> None:
    spec = {"operator": "outside", "min": 40, "max": 70}
    assert _eval_condition(30.0, spec) is True
    assert _eval_condition(80.0, spec) is True
    assert _eval_condition(50.0, spec) is False
    assert _eval_condition(40.0, spec) is False  # bordes inclusivos
    assert _eval_condition(70.0, spec) is False


def test_outside_missing_bounds() -> None:
    assert _eval_condition(50.0, {"operator": "outside", "min": 40}) is False
    assert _eval_condition(50.0, {"operator": "outside"}) is False


def test_threshold_missing() -> None:
    assert _eval_condition(50.0, {"operator": "lt"}) is False


def test_unknown_operator() -> None:
    assert _eval_condition(50.0, {"operator": "eq", "threshold": 50}) is False
