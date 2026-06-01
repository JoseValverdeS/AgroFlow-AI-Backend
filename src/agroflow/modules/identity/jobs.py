"""Jobs background del modulo identity (registrados en el scheduler).

Job principal: `purge_expired_sessions_job` — borra (hard delete) rows de
`sessions` cuyo `expires_at` ya paso. Estos refresh tokens no pueden ser
usados (el service los rechaza igualmente), pero acumular sesiones viejas
crece la tabla indefinidamente.

Se corre 1 vez por dia por default.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete

from agroflow.core.db import AsyncSessionLocal
from agroflow.core.logging import get_logger
from agroflow.modules.identity.models import Session

log = get_logger(__name__)


SESSIONS_PURGE_INTERVAL_S = 24 * 60 * 60  # 24h


async def purge_expired_sessions_job() -> None:
    """Hard-delete de sesiones con expires_at < now.

    Diseno:
      - Hard delete (no soft) porque ya estan expiradas y no aportan valor.
      - Tambien borra sesiones revocadas con expires_at vencido (las
        revocadas sin vencer se mantienen como evidencia hasta vencer).
    """
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session:
        stmt = delete(Session).where(Session.expires_at < now)
        result = await session.execute(stmt)
        await session.commit()
        deleted = result.rowcount or 0
        if deleted:
            log.info("sessions_purged", count=deleted)
        else:
            log.debug("sessions_purge_no_op")


__all__ = ["SESSIONS_PURGE_INTERVAL_S", "purge_expired_sessions_job"]
