# =============================================================================
# AgroFlow AI - Backend Dockerfile (produccion Fly.io)
#
# Multi-stage:
#   - `deps`    instala dependencias en un venv aislado a partir de pyproject.
#               Necesita `src/` y `README.md` porque pyproject usa
#               `setuptools.packages.find { where = ["src"] }` y `readme=README.md`.
#   - `runtime` copia solo el venv + alembic + scripts. El codigo ya esta
#               instalado en el venv via `pip install .`.
#
# Notas:
#   - Python 3.11 alineado con `requires-python` de pyproject.toml.
#   - Usuario no-root (`agroflow`, uid 1001) por seguridad.
#   - `--proxy-headers` para que FastAPI respete X-Forwarded-* del proxy Fly.
# =============================================================================

FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# ---------- deps stage --------------------------------------------------------
FROM base AS deps

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

RUN python -m venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Necesario para `pip install .`:
#   - pyproject.toml (config del package)
#   - README.md      (referenciado por `readme = "README.md"`)
#   - src/           (donde estan los paquetes a buildear)
COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip \
 && pip install .

# ---------- runtime stage ----------------------------------------------------
FROM base AS runtime

RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd -r -g 1001 agroflow \
 && useradd -r -u 1001 -g agroflow -m -d /home/agroflow agroflow

# El venv ya contiene el package `agroflow` instalado.
COPY --from=deps /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# alembic y scripts NO son parte del package Python, hay que copiarlos.
COPY --chown=agroflow:agroflow alembic ./alembic
COPY --chown=agroflow:agroflow alembic.ini ./
COPY --chown=agroflow:agroflow scripts ./scripts

# Tambien copiamos src/ por si algun script o alembic env.py lo necesita
# directamente (alembic.ini tiene `prepend_sys_path = src`).
COPY --chown=agroflow:agroflow src ./src

ENV PYTHONPATH=/app/src

USER agroflow

EXPOSE 8000

CMD ["uvicorn", "agroflow.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
