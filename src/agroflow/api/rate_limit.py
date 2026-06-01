"""Rate limiter in-memory para endpoints sensibles (auth/claim).

Diseno minimo:
- Sliding window counter por (IP, bucket).
- In-process (sin Redis) — alcanza para single-instance / dev.
- Para multi-instancia en produccion: poner un reverse proxy con
  rate limiting (nginx, traefik, cloudflare) en frente del backend.

Uso como dependency:

    @router.post("/login", dependencies=[Depends(rate_limit("auth_login", 10, 60))])
    async def login(...): ...

Limites recomendados (declarados en los router files):
- /v1/auth/login    : 10 req / 60s por IP
- /v1/auth/register :  5 req / 60s por IP
- /v1/auth/refresh  : 30 req / 60s por IP
- /v1/devices/claim :  5 req / 60s por IP (evita brute-force de claim_codes)
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request

from agroflow.api.errors import ApiError


class _SlidingWindow:
    """Buckets en memoria: por cada key, una deque de timestamps."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def hit_and_check(
        self, key: str, *, limit: int, window_s: int
    ) -> tuple[bool, int]:
        """Registra un hit y devuelve (allowed, retry_in_s)."""
        now = time.monotonic()
        async with self._lock:
            q = self._buckets.setdefault(key, deque())
            # Drop expirados
            cutoff = now - window_s
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                # Esta lleno: retry_in_s desde el mas viejo
                retry = max(0, int(q[0] + window_s - now)) + 1
                return False, retry
            q.append(now)
            return True, 0


_window = _SlidingWindow()


def _reset_for_tests() -> None:
    """Limpia el estado del rate limiter. Solo para uso en tests."""
    _window._buckets.clear()


def rate_limit(bucket: str, limit: int, window_s: int) -> Callable:
    """Devuelve una dependencia FastAPI que aplica rate limit por IP."""

    async def _dep(request: Request) -> None:
        # Resolver IP: x-forwarded-for o request.client.host
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            client_ip = forwarded.split(",", 1)[0].strip()
        else:
            client_ip = request.client.host if request.client else "unknown"

        key = f"{bucket}:{client_ip}"
        allowed, retry_in_s = await _window.hit_and_check(
            key, limit=limit, window_s=window_s
        )
        if not allowed:
            raise ApiError(
                status_code=429,
                code="rate_limit.exceeded",
                message=f"Demasiados intentos. Reintentá en {retry_in_s}s.",
                details={"retry_in_s": retry_in_s, "limit": limit, "window_s": window_s},
            )

    return _dep


__all__ = ["rate_limit"]
