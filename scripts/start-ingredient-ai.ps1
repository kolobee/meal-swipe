param([switch]$Stop)

$ErrorActionPreference = "Stop"
$models = Join-Path (Split-Path -Parent $PSScriptRoot) "models"
$exe = Join-Path $models "llama-vulkan\llama-server.exe"
$weights = Join-Path $models "Qwen3-14B-Q4_K_M.gguf"
$preset = Join-Path $PSScriptRoot "ingredient-model.ini"
$endpoint = "http://127.0.0.1:18089"

function Get-ProjectServerKind($process) {
    if ($process.ExecutablePath -ne $exe -or !$process.CommandLine) { return }
    if ($process.CommandLine.Contains('--models-preset "' + $preset + '"')) { return "router" }
    if ($process.CommandLine.Contains('-m "' + $weights + '"') -and $process.CommandLine.Contains('--alias qwen3-14b-q4km')) { return "legacy" }
}

if ($Stop) {
    foreach ($process in Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'") {
        if (Get-ProjectServerKind $process) {
            # The router may own a running GPU worker. Stop the identified project's whole process tree.
            taskkill.exe /PID $process.ProcessId /T /F | Out-Host
            if ($LASTEXITCODE -ne 0 -and (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue)) {
                throw "Could not stop the ingredient server (PID $($process.ProcessId))"
            }
        }
    }
    return
}

New-Item -ItemType Directory -Force -Path $models | Out-Null

function Get-VerifiedFile($url, $target, $digest) {
    $part = "$target.download"
    curl.exe --fail --location --retry 3 --continue-at - --output $part $url
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $url" }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $part).Hash -ne $digest) { throw "SHA256 mismatch for $part" }
    Move-Item -LiteralPath $part -Destination $target
}

if (!(Test-Path -LiteralPath $exe)) {
    $zip = Join-Path $models "llama-b12651-vulkan.zip"
    Get-VerifiedFile "https://github.com/ggml-org/llama.cpp/releases/download/b12651/llama-b12651-bin-win-vulkan-x64.zip" $zip "E58FA9A137D8046C69334005AD6FB3E904DDC7E56F2A61AD1B844335826EF3F4"
    Expand-Archive -LiteralPath $zip -DestinationPath (Split-Path $exe) -Force
}
if (!(Test-Path -LiteralPath $weights)) {
    Get-VerifiedFile "https://huggingface.co/Qwen/Qwen3-14B-GGUF/resolve/main/Qwen3-14B-Q4_K_M.gguf" $weights "500a8806e85ee9c83f3ae08420295592451379b4f8cf2d0f41c15dffeb6b81f0"
}
$listener = Get-NetTCPConnection -State Listen -LocalPort 18089 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
    $kind = Get-ProjectServerKind $process
    if ($kind -eq "router") {
        Write-Output "Ingredient model router already running at $endpoint"
        return
    }
    if ($kind -ne "legacy") { throw "Port 18089 is in use by another application" }
    # Replace the project's previous single-model server when upgrading.
    Stop-Process -Id $process.ProcessId
    Wait-Process -Id $process.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
}
$log = Join-Path $models "ingredient-router.log"
$argsList = @("--models-preset", ('"' + $preset + '"'), "--models-max", "1", "--host", "127.0.0.1", "--port", "18089", "--no-webui")
$server = Start-Process -FilePath $exe -ArgumentList $argsList -WorkingDirectory $models -WindowStyle Hidden -PassThru -RedirectStandardError $log
for ($i = 0; $i -lt 30; $i++) {
    if ($server.HasExited) { throw "Ingredient router stopped. See $log" }
    try {
        $list = Invoke-RestMethod "$endpoint/models" -TimeoutSec 2
        if ($list.data.id -contains "qwen3-14b-q4km") { Write-Output "Ingredient model router ready at $endpoint"; return }
    } catch {}
    Start-Sleep -Seconds 1
}
if (!$server.HasExited) { $server.Kill() }
throw "Ingredient router startup timed out. See $log"
