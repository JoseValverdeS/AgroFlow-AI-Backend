#requires -Version 5.1
<#
.SYNOPSIS
    Pruebas E2E del backend AgroFlow contra produccion (Fly.io).

.DESCRIPTION
    Corre las pruebas de la Etapa 4 del plan de deploy contra el backend
    desplegado en https://agroflow-api.fly.dev. Cada prueba reporta OK / FAIL
    con resumen final.

    Las pruebas dependen entre si (login -> token -> farm con token, etc).
    Si una falla, las siguientes se saltan.

.PARAMETER BaseUrl
    URL base del backend. Default: produccion en Fly.

.PARAMETER EmailDomain
    Dominio del email de prueba. Default: example.com (RFC reservado).

.EXAMPLE
    ./deploy/fly/scripts/e2e-tests.ps1
    ./deploy/fly/scripts/e2e-tests.ps1 -BaseUrl http://localhost:8000

.NOTES
    Test 10 (MQTT publish) NO se hace aca porque requiere conectividad MQTT
    desde la PC al broker (1883/IPv6). Ver instrucciones al final del script.
#>

[CmdletBinding()]
param(
    [string]$BaseUrl     = "https://agroflow-api.fly.dev",
    [string]$EmailDomain = "example.com"
)

$ErrorActionPreference = "Continue"   # no abortar al primer fallo

# --- Estado --------------------------------------------------------------
$global:Results = [ordered]@{}
$global:Token   = $null
$global:Headers = @{}
$global:UserEmail = "e2e+$(Get-Random)@$EmailDomain"
$global:Password  = "Test1234!Strong"
$global:OrgName   = "AgroFlow E2E $(Get-Random -Maximum 999)"
$global:FarmId    = $null
$global:ZoneId    = $null
$global:TemplateId = $null
$global:BatchId   = $null
$global:ClaimCode = $null

# --- Helpers -------------------------------------------------------------
function Section { param([string]$Title)
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
}

function Pass { param([string]$Name, [string]$Detail = "")
    Write-Host "  [OK]   $Name" -ForegroundColor Green
    if ($Detail) { Write-Host "         $Detail" -ForegroundColor DarkGray }
    $global:Results[$Name] = "OK"
}

function Fail { param([string]$Name, [string]$Detail = "")
    Write-Host "  [FAIL] $Name" -ForegroundColor Red
    if ($Detail) { Write-Host "         $Detail" -ForegroundColor Yellow }
    $global:Results[$Name] = "FAIL"
}

function Invoke-Api {
    param(
        [Parameter(Mandatory)][string]$Method,
        [Parameter(Mandatory)][string]$Path,
        [object]$Body = $null,
        [hashtable]$Headers = @{},
        [int[]]$ExpectStatus = @(200, 201, 204)
    )
    $uri = "$BaseUrl$Path"
    $params = @{
        Method  = $Method
        Uri     = $uri
        Headers = $Headers
        TimeoutSec = 30
        ErrorAction = "Stop"
    }
    if ($Body -ne $null) {
        $params.ContentType = "application/json"
        $params.Body = ($Body | ConvertTo-Json -Depth 10 -Compress)
    }
    try {
        $params.UseBasicParsing = $true
        $resp = Invoke-WebRequest @params
        $status = [int]$resp.StatusCode
        $data = $null
        if ($resp.Content) {
            try { $data = $resp.Content | ConvertFrom-Json } catch { $data = $resp.Content }
        }
        return @{ Ok = ($ExpectStatus -contains $status); Status = $status; Data = $data; Raw = $resp.Content }
    } catch {
        $status = 0
        $body = ""
        if ($_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode.value__
            try {
                $stream = $_.Exception.Response.GetResponseStream()
                $reader = New-Object System.IO.StreamReader($stream)
                $body = $reader.ReadToEnd()
            } catch {}
        }
        return @{ Ok = ($ExpectStatus -contains $status); Status = $status; Data = $body; Raw = $body; Error = $_.Exception.Message }
    }
}

# ========================================================================
# TEST 1 - Health check
# ========================================================================
Section "Test 1: Health check"
$r = Invoke-Api -Method GET -Path "/health"
if ($r.Ok -and $r.Data.db -eq $true) {
    Pass "health" "status=$($r.Data.status), db=$($r.Data.db), env=$($r.Data.env), v=$($r.Data.version)"
} else {
    Fail "health" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 2 - Register
# ========================================================================
Section "Test 2: Register usuario + org"
$registerBody = @{
    email = $global:UserEmail
    password = $global:Password
    fullName = "Emanuel E2E Test"
    organizationName = $global:OrgName
}
$r = Invoke-Api -Method POST -Path "/v1/auth/register" -Body $registerBody -ExpectStatus @(201)
$accessToken = if ($r.Data.accessToken) { $r.Data.accessToken } else { $r.Data.access_token }
if ($r.Ok -and $accessToken) {
    Pass "register" "email=$global:UserEmail org=$global:OrgName"
    $global:Token = $accessToken
} else {
    Fail "register" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 3 - Login
# ========================================================================
Section "Test 3: Login (JSON)"
$loginBody = @{ email = $global:UserEmail; password = $global:Password }
$r = Invoke-Api -Method POST -Path "/v1/auth/login" -Body $loginBody
$accessToken = if ($r.Data.accessToken) { $r.Data.accessToken } else { $r.Data.access_token }
if ($r.Ok -and $accessToken) {
    Pass "login" "access_token len=$($accessToken.Length)"
    $global:Token = $accessToken
    $global:Headers = @{ Authorization = "Bearer $global:Token" }
} else {
    Fail "login" "status=$($r.Status) data=$($r.Raw)"
}

# Si no hay token, no tiene sentido continuar
if (-not $global:Token) {
    Write-Host ""
    Write-Host "Sin token, abortando tests siguientes." -ForegroundColor Red
    return
}

# ========================================================================
# TEST 4 - GET /v1/me
# ========================================================================
Section "Test 4: GET /v1/me (verifica JWT)"
$r = Invoke-Api -Method GET -Path "/v1/me" -Headers $global:Headers
if ($r.Ok -and $r.Data.email -eq $global:UserEmail) {
    Pass "me" "id=$($r.Data.id) email=$($r.Data.email)"
} else {
    Fail "me" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 5 - GET /v1/audit-logs
# ========================================================================
Section "Test 5: Audit log (debe tener login + register)"
$r = Invoke-Api -Method GET -Path "/v1/audit-logs" -Headers $global:Headers
if ($r.Ok) {
    $count = if ($r.Data -is [array]) { $r.Data.Count } else { ($r.Data | Get-Member -MemberType Properties).Count }
    Pass "audit-logs" "entradas devueltas: $count"
} else {
    Fail "audit-logs" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 6 - GET /metrics (Prometheus)
# ========================================================================
Section "Test 6: Metrics Prometheus"
try {
    $resp = Invoke-WebRequest -Uri "$BaseUrl/metrics" -TimeoutSec 30 -ErrorAction Stop -UseBasicParsing
    $hasAgroflow = $resp.Content -match "agroflow_"
    if ($resp.StatusCode -eq 200 -and $hasAgroflow) {
        $lines = ($resp.Content -split "`n").Count
        Pass "metrics" "$lines lineas, contiene metricas 'agroflow_*'"
    } else {
        Fail "metrics" "status=$($resp.StatusCode) no contiene metricas agroflow_*"
    }
} catch {
    Fail "metrics" $_.Exception.Message
}

# ========================================================================
# TEST 7 - Crear farm
# ========================================================================
Section "Test 7: Crear farm"
$farmBody = @{
    name = "Finca E2E"
    location_lat = 19.4326
    location_lon = -99.1332
    area_m2 = 5000
    notes = "Creada por e2e-tests.ps1"
}
$r = Invoke-Api -Method POST -Path "/v1/farms" -Body $farmBody -Headers $global:Headers -ExpectStatus @(201)
if ($r.Ok -and $r.Data.id) {
    Pass "create-farm" "id=$($r.Data.id) name=$($r.Data.name)"
    $global:FarmId = $r.Data.id
} else {
    Fail "create-farm" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 8 - Crear zone con thresholds
# ========================================================================
if ($global:FarmId) {
    Section "Test 8: Crear zone con thresholds"
    $zoneBody = @{
        name = "Zona 1"
        crop_type = "tomate"
        area_m2 = 1000
        status = "planning"
        thresholds = @{
            soil_moisture = @{ min = 30; max = 70 }
            air_temp = @{ min = 18; max = 32 }
        }
        notes = "thresholds para alertas"
    }
    $r = Invoke-Api -Method POST -Path "/v1/farms/$($global:FarmId)/zones" -Body $zoneBody -Headers $global:Headers -ExpectStatus @(201)
    if ($r.Ok -and $r.Data.id) {
        $crop = if ($r.Data.cropType) { $r.Data.cropType } else { $r.Data.crop_type }
        Pass "create-zone" "id=$($r.Data.id) crop=$crop"
        $global:ZoneId = $r.Data.id
    } else {
        Fail "create-zone" "status=$($r.Status) data=$($r.Raw)"
    }
}

# ========================================================================
# TEST 9 - Crear device template
# ========================================================================
Section "Test 9: Crear device template (necesario para batch)"
$templateBody = @{
    vendor = "Espressif"
    model_code = "XIAO-ESP32-C3"
    display_name = "XIAO ESP32-C3 + DHT22"
    description = "MCU con sensor de temp/humedad para E2E"
    device_kind = "mcu"
    hardware_json = @{ chip = "ESP32-C3"; flash_mb = 4 }
    peripherals_json = @{ sensors = @("dht22") }
    suggested_roles = @("sensors")
}
$r = Invoke-Api -Method POST -Path "/v1/device-templates" -Body $templateBody -Headers $global:Headers -ExpectStatus @(201)
if ($r.Ok -and $r.Data.id) {
    $model = if ($r.Data.modelCode) { $r.Data.modelCode } else { $r.Data.model_code }
    Pass "create-template" "id=$($r.Data.id) model=$model"
    $global:TemplateId = $r.Data.id
} else {
    Fail "create-template" "status=$($r.Status) data=$($r.Raw)"
}

# ========================================================================
# TEST 10 - Provisioning batch (3 codigos)
# ========================================================================
if ($global:TemplateId) {
    Section "Test 10: Provisioning batch (3 codigos AGR-XXXX-XXXX)"
    $batchBody = @{
        template_id = $global:TemplateId
        count = 3
        notes = "lote e2e"
    }
    $r = Invoke-Api -Method POST -Path "/v1/provisioning/batches" -Body $batchBody -Headers $global:Headers -ExpectStatus @(201)
    $batchId = if ($r.Data.batchId) { $r.Data.batchId } else { $r.Data.batch_id }
    if ($r.Ok -and $batchId) {
        $global:BatchId = $batchId
        # El response trae provisionedDevices con claimCode (camelCase)
        $devs = @()
        if ($r.Data.provisionedDevices)    { $devs = $r.Data.provisionedDevices }
        elseif ($r.Data.provisioned_devices) { $devs = $r.Data.provisioned_devices }
        elseif ($r.Data.devices)            { $devs = $r.Data.devices }
        $codes = @()
        foreach ($d in $devs) {
            $c = if ($d.claimCode) { $d.claimCode } else { $d.claim_code }
            if ($c) { $codes += $c }
        }
        $global:ClaimCode = if ($codes.Count -gt 0) { $codes[0] } else { $null }
        Pass "provisioning-batch" "batch=$($global:BatchId) codes=$($codes -join ',')"
    } else {
        Fail "provisioning-batch" "status=$($r.Status) data=$($r.Raw)"
    }
}

# Fallback: si no extrajimos el claim_code del POST, listarlo
if ($global:BatchId -and -not $global:ClaimCode) {
    $rList = Invoke-Api -Method GET -Path "/v1/provisioning/batches/$($global:BatchId)" -Headers $global:Headers
    if ($rList.Ok -and $rList.Data.Count -gt 0) {
        $first = $rList.Data[0]
        $global:ClaimCode = if ($first.claimCode) { $first.claimCode } else { $first.claim_code }
        Write-Host "  Recuperado claim_code via GET: $($global:ClaimCode)" -ForegroundColor DarkGray
    }
}

# ========================================================================
# TEST 11 - Claim device
# ========================================================================
if ($global:ClaimCode -and $global:ZoneId) {
    Section "Test 11: Claim device"
    # ClaimDeviceIn NO usa populate_by_name; solo acepta snake_case en input.
    $claimBody = @{
        claim_code = $global:ClaimCode
        zone_id    = "$($global:ZoneId)"   # forzar string para UUID
        name       = "Sensor E2E"
    }
    $r = Invoke-Api -Method POST -Path "/v1/devices/claim" -Body $claimBody -Headers $global:Headers -ExpectStatus @(201)
    if ($r.Ok) {
        $mqttUser = if ($r.Data.mqttUsername) { $r.Data.mqttUsername } else { $r.Data.mqtt_username }
        Pass "claim-device" "device creado, mqtt_username=$mqttUser"
    } else {
        Fail "claim-device" "status=$($r.Status) data=$($r.Raw)"
    }
}

# ========================================================================
# TEST 12 - Rate limit en register (6 intentos -> el 6to debe ser 429)
# ========================================================================
Section "Test 12: Rate limit (6 registers seguidos -> 429)"
$rateOk = $false
$lastStatus = 0
for ($i = 1; $i -le 6; $i++) {
    $body = @{
        email = "rate-$i-$(Get-Random)@$EmailDomain"
        password = "Rate1234!Limit"
        organizationName = "RateOrg$i-$(Get-Random)"
    }
    $r = Invoke-Api -Method POST -Path "/v1/auth/register" -Body $body -ExpectStatus @(201, 429)
    $lastStatus = $r.Status
    if ($r.Status -eq 429) { $rateOk = $true; break }
}
if ($rateOk) {
    Pass "rate-limit" "intento #$i devolvio 429 (esperado)"
} else {
    Fail "rate-limit" "no se gatillo el rate limit en 6 intentos (last status=$lastStatus)"
}

# ========================================================================
# Resumen final
# ========================================================================
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Resumen E2E" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

$ok   = ($global:Results.Values | Where-Object { $_ -eq "OK" }).Count
$fail = ($global:Results.Values | Where-Object { $_ -eq "FAIL" }).Count
foreach ($k in $global:Results.Keys) {
    $color = if ($global:Results[$k] -eq "OK") { "Green" } else { "Red" }
    Write-Host ("  {0,-22} {1}" -f $k, $global:Results[$k]) -ForegroundColor $color
}
Write-Host ""
Write-Host ("  TOTAL: {0} OK / {1} FAIL" -f $ok, $fail) -ForegroundColor $(if ($fail -eq 0) { "Green" } else { "Yellow" })
Write-Host ""

# ========================================================================
# Notas sobre MQTT (no automatizado aca)
# ========================================================================
Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
Write-Host "Test MQTT publish (manual):" -ForegroundColor DarkGray
Write-Host "  El broker esta en agroflow-mqtt.fly.dev:1883 (solo IPv6 publica)." -ForegroundColor DarkGray
Write-Host "  Para testear desde la VM del backend (recomendado):"
Write-Host "    fly ssh console -a agroflow-api" -ForegroundColor White
Write-Host "    python -c `"import asyncio; from aiomqtt import Client; ...`""
Write-Host "  Si tu PC tiene IPv6, probar:"
Write-Host "    docker run --rm eclipse-mosquitto:2 mosquitto_pub ``" -ForegroundColor White
Write-Host "      -h agroflow-mqtt.fly.dev -p 1883 ``" -ForegroundColor White
Write-Host "      -u backend -P '<MQTT_PASSWORD>' ``" -ForegroundColor White
Write-Host "      -t 'agroflow/test' -m 'hello'" -ForegroundColor White
Write-Host "------------------------------------------------------------" -ForegroundColor DarkGray
