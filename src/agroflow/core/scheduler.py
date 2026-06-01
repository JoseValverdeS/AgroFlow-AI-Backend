"""Wrapper minimo sobre APScheduler (AsyncIOScheduler).

Diseno:
- Un singleton `_scheduler` que el lifespan arranca/detiene.
- Registramos jobs declarativos via `register_job(func, trigger, **kwargs)`.
- Cada job corre con su propia AsyncSession (crea via AsyncSessionLocal).

NO usamos jobstores persistentes — los jobs son funcionales y se
re-declaran en cada arranque del proceso. Esto evita la dependencia
contra una tabla extra en la DB.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from agroflow.core.logging import get_logger

log = get_logger(__name__)


_scheduler: AsyncIOScheduler | None = None


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone="UTC")
    return _scheduler


def start_scheduler() -> None:
    sch = get_scheduler()
    if not sch.running:
        sch.start()
        log.info("scheduler_started")


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        log.info("scheduler_stopped")
    _scheduler = None


def register_interval_job(
    func: Callable[..., Any],
    *,
    seconds: int,
    job_id: str,
    kwargs: dict[str, Any] | None = None,
    misfire_grace_time: int = 30,
) -> None:
    """Registra (o reemplaza) un job que corre cada N segundos."""
    sch = get_scheduler()
    sch.add_job(
        func,
        trigger=IntervalTrigger(seconds=seconds),
        id=job_id,
        kwargs=kwargs or {},
        replace_existing=True,
        misfire_grace_time=misfire_grace_time,
        coalesce=True,
        max_instances=1,
    )
    log.info("scheduler_job_registered", job_id=job_id, seconds=seconds)


__all__ = [
    "get_scheduler",
    "register_interval_job",
    "start_scheduler",
    "stop_scheduler",
]
