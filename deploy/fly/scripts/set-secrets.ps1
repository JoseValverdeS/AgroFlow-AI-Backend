#requires -Version 5.1
<#
.SYNOPSIS
    Configura interactivamente los secrets de las 3 apps de Fly.

.DESCRIPTION
    Genera passwords seguros, los muestra UNA SOLA VEZ en pantalla para que el
    operador los guarde en un password manager, y los inyecta como secrets en
    Fly.io. También genera el `pwfile` de Mosquitto con la password hasheada.

    Requisitos:
        - bootstrap.ps1 ya ejecutado (apps creadas).
        - Docker Desktop corriendo (para generar el pwfile de Mosquitto).
        - Python instalado (para `secrets.token_urlsafe`).

.PARAMETER CorsOrigins
    Orígenes CORS permitidos, separados por coma. Default acepta localhost dev
    y el dominio público de Vercel cuando esté listo.

.EXAMPLE
    ./deploy/fly/scripts/set-secrets.ps1
    ./deploy/fly/scripts/set-secrets.ps1 -CorsOrigins "https://app.agroflow.com,http://localhost:8081"
#>

[CmdletBinding()]
param(
    [string]$CorsOrigins = "http://localhost:8081,http://localhost:19006"
)

$ErrorActionPreference = "Stop"
$repoRoot = Resolve-Path "$PSScriptRoot/../../.."

function Write-Step {
    param([string]$Msg)
    Write-Host ""
    Write-Host "=== $Msg ===" -ForegroundColor Cyan
}

function Get-PythonCommand {
    foreach ($name in @("python", "python3", "py")) {
        $c = Get-Command $name -ErrorAction SilentlyContinue
        if ($c) { return $c.Source }
    }
    throw "Python no encontrado en PATH (probé: python, python3, py)."
}

function New-SecurePassword {
    param([int]$Bytes = 32)
    $py = Get-PythonCommand
    return (& $py -c "import secrets; print(secrets.token_urlsafe($Bytes))").Trim()
}

# --- Sanidad --------------------------------------------------------------
Write-Step "Verificando dependencias"
foreach ($cmd in @("fly", "docker", "python")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        if ($cmd -eq "python" -and (Get-Command python3 -ErrorAction SilentlyContinue)) {
            continue
        }
        throw "'$cmd' no está en PATH."
    }
}

# --- Generar passwords ----------------------------------------------------
Write-Step "Generando passwords seguros"
$pgPass   = New-SecurePassword -Bytes 32
$mqttPass = New-SecurePassword -Bytes 32
$jwt      = New-SecurePassword -Bytes 48

Write-Host ""
Write-Host "Guardalos en tu password manager AHORA:" -ForegroundColor Yellow
Write-Host "----------------------------------------------------------------"
Write-Host "POSTGRES_PASSWORD = $pgPass"
Write-Host "MQTT_PASSWORD     = $mqttPass"
Write-Host "JWT_SECRET        = $jwt"
Write-Host "----------------------------------------------------------------"
Write-Host ""
$confirm = Read-Host "¿Los guardaste? Escribí 'si' para continuar"
if ($confirm -ne "si") {
    Write-Host "Abortado. Volvé a correr cuando los tengas guardados." -ForegroundColor Red
    exit 1
}

# --- Postgres -------------------------------------------------------------
Write-Step "Configurando secret de agroflow-db"
& fly secrets set "POSTGRES_PASSWORD=$pgPass" -a agroflow-db --stage
if ($LASTEXITCODE -ne 0) { throw "Falló set POSTGRES_PASSWORD" }

# --- Mosquitto pwfile -----------------------------------------------------
Write-Step "Generando pwfile de Mosquitto (Docker)"
$pwfilePath = Join-Path $repoRoot "deploy/fly/mqtt/pwfile"

# Asegurar carpeta destino
$pwfileDir = Split-Path $pwfilePath -Parent
if (-not (Test-Path $pwfileDir)) { New-Item -ItemType Directory -Path $pwfileDir | Out-Null }

# `mosquitto_passwd -b -c` crea el archivo con header. Lo redirigimos a stdout
# y luego escribimos a disco con encoding ascii sin BOM.
$dockerOut = & docker run --rm eclipse-mosquitto:2 sh -c "mosquitto_passwd -b -c /tmp/pw backend '$mqttPass' >/dev/null && cat /tmp/pw"
if ($LASTEXITCODE -ne 0) { throw "Docker / mosquitto_passwd falló. ¿Docker Desktop corriendo?" }

# .NET para escribir sin BOM (Out-File -Encoding ascii a veces agrega BOM en PS 5.1)
[System.IO.File]::WriteAllText($pwfilePath, $dockerOut.TrimEnd(), [System.Text.Encoding]::ASCII)
Write-Host "Creado: $pwfilePath" -ForegroundColor Green
Write-Host "Contenido (verificación):"
Get-Content $pwfilePath

# --- Backend secrets ------------------------------------------------------
Write-Step "Configurando secrets de agroflow-api"
$databaseUrl = "postgresql+asyncpg://agroflow:$pgPass@agroflow-db.internal:5432/agroflow"

# Setear todos los secrets en una sola llamada (--stage para que no redeploye ya)
$secretArgs = @(
    "secrets", "set",
    "DATABASE_URL=$databaseUrl",
    "JWT_SECRET=$jwt",
    "MQTT_HOST=agroflow-mqtt.internal",
    "MQTT_PASSWORD=$mqttPass",
    "MQTT_CLIENT_ID=agroflow-backend-prod",
    "APP_CORS_ORIGINS=$CorsOrigins",
    "-a", "agroflow-api",
    "--stage"
)
& fly @secretArgs
if ($LASTEXITCODE -ne 0) { throw "Falló set secrets en agroflow-api" }

Write-Host ""
Write-Host "Secrets configurados (en stage; se aplican al próximo deploy)." -ForegroundColor Green
Write-Host ""
Write-Host "Próximo paso:" -ForegroundColor Yellow
Write-Host "  ./deploy/fly/scripts/deploy-all.ps1"
Write-Host ""
