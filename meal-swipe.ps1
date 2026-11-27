param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet("start", "stop")]
    [string]$Action
)

$ErrorActionPreference = "Stop"
$aiScript = Join-Path $PSScriptRoot "scripts\start-ingredient-ai.ps1"
$compose = @("compose", "-f", "compose.yaml", "-f", "compose.lan.yaml", "-f", "compose.ai.yaml")

function Test-DockerEngine {
    $ErrorActionPreference = "Continue"
    docker info --format '{{.ServerVersion}}' *> $null
    return ($LASTEXITCODE -eq 0)
}

function Start-DockerEngine {
    if (Test-DockerEngine) { return }
    $desktop = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (!(Test-Path -LiteralPath $desktop)) { throw "Start your Docker engine and run this command again." }
    Write-Host "Waiting for Docker Desktop..."
    if (!(Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $desktop -WindowStyle Hidden
    }
    $deadline = (Get-Date).AddMinutes(3)
    do {
        Start-Sleep -Seconds 2
        if (Test-DockerEngine) { return }
    } while ((Get-Date) -lt $deadline)
    throw "Docker Desktop did not become ready."
}

function Get-LanAddress {
    $physical = @(Get-NetAdapter -Physical | Where-Object Status -eq Up | Select-Object -ExpandProperty ifIndex)
    $addresses = Get-NetIPConfiguration | Where-Object { $_.InterfaceIndex -in $physical -and $_.IPv4Address } |
        Sort-Object @{Expression = { if ($_.IPv4DefaultGateway) { 0 } else { 1 } }}, @{Expression = { $_.NetIPv4Interface.InterfaceMetric }}
    foreach ($adapter in $addresses) {
        foreach ($ip in $adapter.IPv4Address.IPAddress) {
            if ($ip -and $ip -notlike "169.254.*") { return $ip }
        }
    }
    return "127.0.0.1"
}

function Stop-MealSwipe {
    try {
        if (Test-DockerEngine) {
            docker @compose stop --timeout 35
            if ($LASTEXITCODE -ne 0) { throw "Docker Compose could not stop Meal Swipe." }
        } else {
            Write-Warning "Docker engine is unavailable. Container state cannot be checked."
        }
    } finally {
        & $aiScript -Stop
    }
}

function Start-MealSwipe {
    Start-DockerEngine
    docker @compose config --quiet
    if ($LASTEXITCODE -ne 0) { throw "Check the Docker Compose settings." }
    & $aiScript
    docker @compose up -d --build
    if ($LASTEXITCODE -ne 0) { throw "Compose startup failed. Re-run start after fixing the error, or run stop." }
    $bindings = @(docker @compose port api 8000)
    if ($LASTEXITCODE -ne 0 -or !$bindings.Count) { throw "Could not find the published application port." }
    $localUrl = "http://localhost:" + ($bindings[0].Split(':')[-1])
    $deadline = (Get-Date).AddMinutes(3)
    do {
        try { $health = Invoke-RestMethod "$localUrl/health" -TimeoutSec 3 } catch { $health = $null }
        if ($health.status -eq "ok") {
            Write-Host "Computer  $localUrl/"
            if ($env:LAN_IP -ne "127.0.0.1") { Write-Host "Phone     https://${env:LAN_IP}:8443/" }
            return
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw "API did not become ready. Check 'docker compose logs --tail 40 api'."
}

$lock = [System.Threading.Mutex]::new($false, "Local\MealSwipeLifecycle")
$entered = $false
$previousLan = $env:LAN_IP
Push-Location -LiteralPath $PSScriptRoot
try {
    try { $entered = $lock.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $entered = $true }
    if (!$entered) { throw "Another Meal Swipe start or stop command is running." }
    if (!$previousLan) {
        # Compose requires an address even for stop; stopping never changes port bindings.
        $env:LAN_IP = if ($Action -eq "start") { Get-LanAddress } else { "127.0.0.1" }
    }
    if ($Action -eq "start") { Start-MealSwipe } else { Stop-MealSwipe }
} finally {
    $env:LAN_IP = $previousLan
    Pop-Location
    if ($entered) { $lock.ReleaseMutex() }
    $lock.Dispose()
}
