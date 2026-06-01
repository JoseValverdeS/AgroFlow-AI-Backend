"""Endpoint /metrics que expone Prometheus text format.

NO requiere autenticacion (es practica estandar) pero deberia estar
expuesto SOLO a la red interna en produccion (firewall / ingress rule).
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from agroflow.core.metrics import REGISTRY

router = APIRouter(tags=["health"], include_in_schema=False)


@router.get("/metrics")
async def metrics() -> Response:
    data = generate_latest(REGISTRY)
    return Response(content=data, media_type=CONTENT_TYPE_LATEST)


__all__ = ["router"]
