# Deploy a Fly.io — guía rápida

Documento operativo corto. Para el plan completo y troubleshooting ver
`docs/fly-deploy-plan.md`.

## Estructura

```
deploy/fly/
├── api/
│   └── fly.toml                  Config del backend FastAPI
├── db/
│   ├── fly.toml                  Config de TimescaleDB
│   └── postgresql.conf.example   Tuning para 256 MB (referencia)
├── mqtt/
│   ├── Dockerfile                Imagen Mosquitto + pwfile
│   ├── fly.toml                  Config del broker
│   ├── mosquitto.conf            Listener 1883, sin TLS
│   ├── pwfile                    (generado, NO commitear)
│   └── pwfile.example            Plantilla
└── scripts/
    ├── bootstrap.ps1             Crea apps + volúmenes
    ├── set-secrets.ps1           Genera passwords + setea secrets
    └── deploy-all.ps1            Deploy db → mqtt → api en orden
```

## Primera vez (orden estricto)

```powershell
# Desde la raíz del repo
cd C:\GITHUB\Backend-AgroFlow

# 1. Crear apps y volúmenes en Fly (idempotente)
./deploy/fly/scripts/bootstrap.ps1

# 2. Generar passwords, pwfile de mosquitto, y setear secrets
./deploy/fly/scripts/set-secrets.ps1

# 3. Desplegar las 3 apps en orden
./deploy/fly/scripts/deploy-all.ps1
```

Al terminar deberías ver:

```
{"status":"ok","db":true,"env":"prod","version":"0.1.0"}
```

## Re-deploys

| Cambio | Comando |
|---|---|
| Backend (código Python) | `fly deploy -c deploy/fly/api/fly.toml --remote-only` |
| Mosquitto (config) | `fly deploy -c deploy/fly/mqtt/fly.toml --remote-only` |
| DB (rare) | `fly deploy -c deploy/fly/db/fly.toml --remote-only` |
| Sólo cambiar un secret | `fly secrets set KEY=value -a agroflow-api` |

CI/CD: cualquier push a `main` dispara `.github/workflows/deploy.yml`
que sólo despliega el backend (db y mqtt cambian raramente).

## Comandos esenciales

```powershell
fly apps list
fly status -a agroflow-api
fly logs -a agroflow-api                    # logs en vivo
fly logs -a agroflow-api --no-tail          # últimos N
fly ssh console -a agroflow-api             # shell dentro de la VM
fly proxy 5432 -a agroflow-db               # túnel local → DB
fly releases -a agroflow-api                # historial de deploys
fly secrets list -a agroflow-api            # lista nombres (no valores)
```

## URLs públicas

- API:     https://agroflow-api.fly.dev
- Health:  https://agroflow-api.fly.dev/health
- Docs:    https://agroflow-api.fly.dev/docs
- Metrics: https://agroflow-api.fly.dev/metrics
- MQTT:    mqtt://agroflow-mqtt.fly.dev:1883 (sin TLS — uso interno solamente)

## Región

Primary: `dfw` (Dallas, Texas). Decisión basada en que `gdl` y `mia` no están
disponibles en el catálogo actual de Fly y `dfw` es la más cercana
geográficamente a México y Centroamérica.

Para mover de región (futuro):
```powershell
fly scale count 1 --region lax -a agroflow-api
fly scale count 0 --region dfw -a agroflow-api
```

## Cosas que NO se commitean

- `deploy/fly/mqtt/pwfile` — credenciales hasheadas de Mosquitto.
- Cualquier `.env`, `.env.local`.

Ambos están listados en `.gitignore`.
