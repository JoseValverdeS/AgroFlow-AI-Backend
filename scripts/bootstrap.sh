#!/usr/bin/env bash
# =============================================================================
# AgroFlow AI - bootstrap.sh
#
# Primer arranque del backend en local:
#   1) Verifica que `.env` exista (lo crea desde `.env.example` si no).
#   2) Levanta TimescaleDB y Mosquitto.
#   3) Espera a que la DB esté lista.
#   4) Crea el archivo `passwords` de Mosquitto si no existe.
#   5) Aplica migraciones (cuando el servicio `api` exista en compose).
#
# Uso:  ./scripts/bootstrap.sh
# =============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# 1) .env
if [[ ! -f .env ]]; then
    echo "[bootstrap] .env no existe; copiando desde .env.example"
    cp .env.example .env
    echo "[bootstrap] EDITA .env y vuelve a correr este script."
    exit 1
fi

# 2) Compose up (sólo db + broker para empezar)
echo "[bootstrap] Levantando timescaledb y mosquitto..."
docker compose up -d timescaledb mosquitto

# 3) Esperar a Postgres
echo "[bootstrap] Esperando a Postgres..."
for i in {1..30}; do
    if docker compose exec -T timescaledb pg_isready -U "${POSTGRES_USER:-agroflow}" >/dev/null 2>&1; then
        echo "[bootstrap] Postgres listo."
        break
    fi
    sleep 1
done

# 4) Mosquitto passwords (sólo si el archivo no existe)
if [[ ! -s infra/mosquitto/passwords ]]; then
    echo "[bootstrap] Generando archivo de passwords de Mosquitto (usuario backend)..."
    : > infra/mosquitto/passwords  # crear vacío
    docker compose run --rm --no-deps --entrypoint sh mosquitto -c \
        "mosquitto_passwd -b /mosquitto/config/passwords backend ${MQTT_PASSWORD:-changeme-strong}"
    docker compose kill -s HUP mosquitto || true
fi

# 5) Migraciones (cuando el servicio `api` exista). Por ahora, instrucción.
echo
echo "[bootstrap] Listo. Para aplicar migraciones cuando el servicio api exista:"
echo "    docker compose run --rm api alembic upgrade head"
echo
echo "[bootstrap] Mientras tanto puedes correr Alembic desde el host con uv/pip:"
echo "    uv sync (o pip install -e '.[dev]')"
echo "    alembic upgrade head"
