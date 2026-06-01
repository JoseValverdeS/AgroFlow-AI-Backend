"""Jobs background del modulo irrigation (registrados en el scheduler).

Job principal: `expire_stale_commands_job` — busca comandos en estado
`queued` o `dispatched` que hayan superado el TTL (60 min por default) y
los marca como `expired`. Cada cambio se publica como evento realtime.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from agroflow.core.db import AsyncSessionLocal
from agroflow.core.logging import get_logger
from agroflow.modules.farms.models import Farm, Zone
from agroflow.modules.irrigation.command_repository import CommandRepository
from agroflow.modules.irrigation.models import Command
from agroflow.modules.realtime.events import get_events

log = get_logger(__name__)


COMMAND_TTL_MIN = 60


async def expire_stale_commands_job(ttl_min: int = COMMAND_TTL_MIN) -> None:
    """Marca como expired comandos queued/dispatched mas viejos que ttl_min."""
    cutoff = datetime.now(UTC) - timedelta(minutes=ttl_min)
    repo = CommandRepository()
    events = get_events()

    async with AsyncSessionLocal() as session:
        ids = await repo.expire_old_dispatched(session, older_than=cutoff)
        if not ids:
            await session.commit()
            log.debug("ttl_job_no_op", ttl_min=ttl_min)
            return

        # Resolver org_id de cada comando antes del commit (necesario para el evento)
        stmt = (
            select(Command, Farm.org_id)
            .join(Zone, Zone.id == Command.zone_id)
            .join(Farm, Farm.id == Zone.farm_id)
            .where(Command.id.in_(ids))
        )
        rows = list((await session.execute(stmt)).all())
        await session.commit()

        log.info("ttl_job_expired", count=len(ids))

        for cmd, org_id in rows:
            try:
                await events.command_state_changed(org_id, cmd, "expired")
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "realtime_expire_emit_failed",
                    command_id=str(cmd.id),
                    error=str(exc),
                )


__all__ = ["COMMAND_TTL_MIN", "expire_stale_commands_job"]
