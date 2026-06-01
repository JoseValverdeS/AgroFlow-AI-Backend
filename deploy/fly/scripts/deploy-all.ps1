#requires -Version 5.1
<#
.SYNOPSIS
    Despliega las 3 apps en el orden correcto: db → mqtt → api.

.DESCRIPTION
    Orden importa: el backend necesita que la DB esté arriba para correr
    `alembic upgrade head` como release_command.

    El script espera que:
        - bootstrap.ps1 ya corrió (apps + volúmenes existen).
        - set-secrets.ps1 ya corrió (POSTGRES_PASSWORD, MQTT pwfile, etc).

.PARAMETER SkipDb
    No re-desplegar la DB. Útil para re-deploys del backend solamente.

.PARAMETER SkipMqtt
    No re-desplegar Mosquitto.

.EXAMPLE
    ./deploy/fly/scripts/deploy-all.ps1
    ./deploy/fly/scripts/deploy-all.ps1 -SkipDb -SkipMqtt   # solo backend
#>

[CmdletBinding()]
param(
    [switch]$SkipDb,
    [switch]$SkipMqtt
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot/../../.."

function Write-Step {
    param([string]$Msg)
    Write-Host ""
    Write-Host "=== $Msg ===" -ForegroundColor Cyan
}

function Invoke-Fly {
    param([Parameter(Mandatory)][string[]]$Args, [string]$Label)
    Write-Host ">> fly $($Args -join ' ')"
    & fly @Args
    if ($LASTEXITCODE -ne 0) {
        throw "Falló: $Label (exit=$LASTEXITCODE)"
    }
}

Set-Location $repoRoot

# --- DB -------------------------------------------------------------------
if (-not $SkipDb) {
    Write-Step "Desplegando agroflow-db (TimescaleDB)"
    Invoke-Fly -Args @("deploy", "-c", "deploy/fly/db/fly.toml", "--remote-only") -Label "deploy db"

    Write-Host ""
    Write-Host "Esperando que la DB esté lista (30s)..." -ForegroundColor Yellow
    Start-Sleep -Seconds 30

    Write-Host "Últimas líneas de log:"
    & fly logs -a agroflow-db --no-tail | Select-Object -Last 30
}

# --- Mosquitto ------------------------------------------------------------
if (-not $SkipMqtt) {
    Write-Step "Verificando pwfile de Mosquitto"
    $pwfile = Join-Path $repoRoot "deploy/fly/mqtt/pwfile"
    if (-not (Test-Path $pwfile)) {
        throw "Falta deploy/fly/mqtt/pwfile. Corré set-secrets.ps1 primero."
    }

    Write-Step "Desplegando agroflow-mqtt"
    # IMPORTANTE: hay que cambiar cwd a deploy/fly/mqtt/ porque ahi viven
    # `pwfile` y `mosquitto.conf` que el Dockerfile referencia con paths
    # relativos. Si corremos desde la raiz del repo, Fly toma la raiz como
    # contexto Docker y los COPY fallan con "not found".
    Push-Location (Join-Path $repoRoot "deploy/fly/mqtt")
    try {
        Invoke-Fly -Args @("deploy", "--remote-only") -Label "deploy mqtt"
    } finally {
        Pop-Location
    }
}

# --- Backend --------------------------------------------------------------
Write-Step "Desplegando agroflow-api (FastAPI)"
Write-Host "Esto va a:"
Write-Host "  1. Buildear la imagen Docker (remote)"
Write-Host "  2. Correr 'alembic upgrade head' como release_command"
Write-Host "  3. Lanzar la nueva versión con rolling update"
Write-Host ""
Invoke-Fly -Args @("deploy", "-c", "deploy/fly/api/fly.toml", "--remote-only") -Label "deploy api"

# --- Smoke test -----------------------------------------------------------
Write-Step "Smoke test: GET /health"
Start-Sleep -Seconds 5
try {
    $resp = Invoke-RestMethod -Uri "https://agroflow-api.fly.dev/health" -TimeoutSec 15
    Write-Host ($resp | ConvertTo-Json) -ForegroundColor Green
    if ($resp.db -ne $true) {
        Write-Warning "El backend está arriba pero no se conecta a la DB. Revisar logs:"
        Write-Host "    fly logs -a agroflow-api"
    } else {
        Write-Host "Deploy OK. Backend respondiendo y DB conectada." -ForegroundColor Green
    }
} catch {
    Write-Warning "No se pudo alcanzar /health todavía. Esperá 30s y probá:"
    Write-Host "    curl https://agroflow-api.fly.dev/health"
    Write-Host "    fly logs -a agroflow-api"
}

Write-Host ""
Write-Host "URLs finales:" -ForegroundColor Yellow
Write-Host "  Backend:  https://agroflow-api.fly.dev"
Write-Host "  Health:   https://agroflow-api.fly.dev/health"
Write-Host "  Docs:     https://agroflow-api.fly.dev/docs"
Write-Host "  Metrics:  https://agroflow-api.fly.dev/metrics"
Write-Host "  MQTT:     mqtt://agroflow-mqtt.fly.dev:1883"
Write-Host ""
