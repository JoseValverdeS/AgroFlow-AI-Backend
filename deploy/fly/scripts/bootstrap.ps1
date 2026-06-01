#requires -Version 5.1
<#
.SYNOPSIS
    Crea las 3 apps de Fly (api, db, mqtt) + sus volúmenes persistentes.

.DESCRIPTION
    Se corre UNA SOLA VEZ al inicio del proyecto. Idempotente: si la app o
    el volumen ya existen, Fly devuelve un mensaje claro y el script sigue.

    Después de bootstrap.ps1, correr:
        ./deploy/fly/scripts/set-secrets.ps1
        ./deploy/fly/scripts/deploy-all.ps1

.PARAMETER Region
    Código de región de Fly. Default: dfw (Dallas, Texas) por proximidad a
    México/Centroamérica. Otras opciones: lax, iad, gru.

.PARAMETER Org
    Organización Fly. Default: personal.

.EXAMPLE
    ./deploy/fly/scripts/bootstrap.ps1
    ./deploy/fly/scripts/bootstrap.ps1 -Region lax -Org personal
#>

[CmdletBinding()]
param(
    [string]$Region = "dfw",
    [string]$Org    = "personal"
)

$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Msg)
    Write-Host ""
    Write-Host "=== $Msg ===" -ForegroundColor Cyan
}

function Invoke-FlyOrContinue {
    <#
    Corre un comando de fly. Si tira "already exists" o "name taken",
    sigue sin romper. Cualquier otro error sí aborta.
    #>
    param(
        [Parameter(Mandatory)][string]$Cmd,
        [Parameter(Mandatory)][string]$Label
    )
    Write-Host ">> $Cmd"
    $output = & cmd /c "$Cmd 2>&1"
    $exitCode = $LASTEXITCODE
    Write-Host $output
    if ($exitCode -ne 0) {
        if ($output -match "already exists|name has already been taken|already taken") {
            Write-Host "  (ya existía, OK)" -ForegroundColor Yellow
        } else {
            throw "Falló: $Label (exit=$exitCode)"
        }
    }
}

# Sanidad: que `fly` exista en PATH y el usuario esté logueado.
Write-Step "Verificando flyctl"
try {
    $whoami = & fly auth whoami 2>&1
    if ($LASTEXITCODE -ne 0) { throw $whoami }
    Write-Host "Logueado como: $whoami" -ForegroundColor Green
} catch {
    Write-Error "flyctl no instalado o no logueado. Corré: fly auth login"
    exit 1
}

Write-Step "Creando agroflow-db"
Invoke-FlyOrContinue -Cmd "fly apps create agroflow-db --org $Org" -Label "crear app db"
Invoke-FlyOrContinue -Cmd "fly volumes create agroflow_db_data --size 1 --region $Region --yes -a agroflow-db" -Label "crear volumen db"

Write-Step "Creando agroflow-mqtt"
Invoke-FlyOrContinue -Cmd "fly apps create agroflow-mqtt --org $Org" -Label "crear app mqtt"
Invoke-FlyOrContinue -Cmd "fly volumes create agroflow_mqtt_data --size 1 --region $Region --yes -a agroflow-mqtt" -Label "crear volumen mqtt"

Write-Step "Creando agroflow-api"
Invoke-FlyOrContinue -Cmd "fly apps create agroflow-api --org $Org" -Label "crear app api"
# El backend no necesita volumen — es stateless.

Write-Step "Verificación"
& fly apps list

Write-Host ""
Write-Host "Bootstrap completo." -ForegroundColor Green
Write-Host ""
Write-Host "Próximo paso:" -ForegroundColor Yellow
Write-Host "  ./deploy/fly/scripts/set-secrets.ps1"
Write-Host ""
