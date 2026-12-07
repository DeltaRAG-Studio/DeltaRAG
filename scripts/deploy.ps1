# DeltaRAG one-command launcher for Windows PowerShell.
#
#   .\scripts\deploy.ps1                  # lightweight: API + Studio only, SQLite
#   .\scripts\deploy.ps1 -Demo            # online demo sandbox: Lite + Mock, zero API cost
#   .\scripts\deploy.ps1 -Demo -Proxy nginx
#   .\scripts\deploy.ps1 -Full            # enterprise stack (PostgreSQL, Qdrant, RustFS, Redis)
#   .\scripts\deploy.ps1 -Upgrade         # upgrade in place to latest GHCR image
#   .\scripts\deploy.ps1 -AutoUpdate      # poll GitHub Releases every 5 min via Task Scheduler
#   .\scripts\deploy.ps1 -Port 9090
#   .\scripts\deploy.ps1 -Stop
#   .\scripts\deploy.ps1 -Status
#   .\scripts\deploy.ps1 -Logs
#
# Requires Docker Desktop with the WSL2 backend.
[CmdletBinding()]
param(
  [switch]$Demo,
  [ValidateSet("", "caddy", "nginx")][string]$Proxy = "",
  [string]$Domain = $env:DEMO_DOMAIN,
  [switch]$Full,
  [switch]$Vllm,
  [switch]$Upgrade,
  [string]$Version = "latest",
  [switch]$AutoUpdate,
  [switch]$DisableAutoUpdate,
  [switch]$AutoUpdateStatus,
  [switch]$AutoUpdateOnce,
  [ValidateRange(1, 1440)][int]$IntervalMinutes = 5,
  [switch]$Yes,
  [ValidateRange(1, 65535)][int]$Port = $(if ($env:DELTARAG_APP_PORT) { $env:DELTARAG_APP_PORT } else { 8080 }),
  [string]$Bind = $(if ($env:DELTARAG_APP_BIND_HOST) { $env:DELTARAG_APP_BIND_HOST } else { "127.0.0.1" }),
  [string]$DataDir = $env:DELTARAG_DATA_DIR,
  [switch]$NoBuild,
  [switch]$Stop,
  [switch]$Status,
  [switch]$Logs
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $repoRoot

if ($Demo -and $Full) { throw "-Demo cannot be combined with -Full." }
if ($Vllm -and -not $Full) { throw "-Vllm requires -Full." }
if ($Proxy -and -not $Demo) { throw "-Proxy requires -Demo." }
if ($Upgrade -and ($Version -notmatch '^(latest|v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?)$')) {
  throw "Supply 'latest' or a published version tag such as v0.2.5."
}
if (-not $DataDir) {
  $DataDir = if ($Full) { "./data" } elseif ($Demo) { "./data/demo" } else { "./data/lite" }
}
$dataDirAbs = [System.IO.Path]::GetFullPath((Join-Path $repoRoot $DataDir))
$mode = if ($Full) { "full" } elseif ($Demo) { "demo" } else { "lite" }
$composeFile = if ($Full) { "docker-compose.yml" } elseif ($Demo) { "docker-compose.demo.yml" } else { "docker-compose.lite.yml" }
$imageState = Join-Path $dataDirAbs ".deployment-image"
$versionState = Join-Path $dataDirAbs ".deployment-version"
$logFile = Join-Path $dataDirAbs "autoupdate.log"
$lockFile = Join-Path $dataDirAbs ".autoupdate.lock"
$releaseRepo = if ($env:DELTARAG_RELEASE_REPO) { $env:DELTARAG_RELEASE_REPO } else { "DeltaRAG-Studio/DeltaRAG" }
$slug = ("$mode-" + ($DataDir -replace '^\./', '')).ToLowerInvariant() -replace '[^a-z0-9]+', '-' -replace '^-|-$', ''
$taskName = "DeltaRAG-AutoUpdate-$slug"

function Write-AutoLog([string]$Message) {
  New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null
  $stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  $line = "[$stamp] $Message"
  Add-Content -Path $logFile -Value $line
  Write-Host $line
}

function Get-LatestReleaseTag {
  try {
    $resp = Invoke-RestMethod -Uri "https://api.github.com/repos/$releaseRepo/releases/latest" -Headers @{ "User-Agent" = "DeltaRAG-Deploy/1.0" } -TimeoutSec 15
    $tag = [string]$resp.tag_name
    if ($tag -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') { return $tag }
  } catch { }
  return $null
}

function Get-CurrentDeployedVersion {
  if (Test-Path $versionState) {
    $v = (Get-Content $versionState -Raw).Trim()
    if ($v -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') { return $v }
  }
  if (Test-Path $imageState) {
    $img = (Get-Content $imageState -Raw).Trim()
    if ($img -match ':(v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?)$') { return $Matches[1] }
  }
  try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/v1/system/health" -TimeoutSec 3
    if ($h.version) {
      $v = if ($h.version.StartsWith("v")) { $h.version } else { "v$($h.version)" }
      if ($v -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') { return $v }
    }
  } catch { }
  return $null
}

function Get-TickArgs {
  $parts = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$repoRoot\scripts\deploy.ps1`"")
  if ($Full) { $parts += "-Full" }
  if ($Vllm) { $parts += "-Vllm" }
  if ($Demo) { $parts += "-Demo" }
  if ($Proxy) { $parts += @("-Proxy", $Proxy) }
  if ($Domain) { $parts += @("-Domain", "`"$Domain`"") }
  $parts += @("-Port", "$Port", "-Bind", "`"$Bind`"", "-DataDir", "`"$dataDirAbs`"", "-AutoUpdateOnce")
  return ($parts -join " ")
}

if ($AutoUpdateStatus) {
  $cur = Get-CurrentDeployedVersion
  Write-Host "Auto-update status ($taskName)"
  Write-Host "  Mode:            $mode (data: $dataDirAbs)"
  Write-Host "  Current version: $(if ($cur) { $cur } else { 'unknown' })"
  $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
  if ($task) {
    Write-Host "  Task Scheduler:  installed (State: $($task.State))"
  } else {
    Write-Host "  Task Scheduler:  not installed"
  }
  if (Test-Path $logFile) {
    Write-Host "  Recent logs ($logFile):"
    Get-Content $logFile -Tail 10 | ForEach-Object { Write-Host "    $_" }
  }
  exit 0
}

if ($DisableAutoUpdate) {
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "Auto-update task '$taskName' disabled and removed."
  exit 0
}

if ($AutoUpdate) {
  $argStr = Get-TickArgs
  Write-Host "DeltaRAG Auto-Update Setup (Windows Task Scheduler)"
  Write-Host "  Mode:       $mode (data: $dataDirAbs)"
  Write-Host "  Task name:  $taskName"
  Write-Host "  Schedule:   at logon + every $IntervalMinutes minute(s)"
  Write-Host "  Source:     https://github.com/$releaseRepo/releases/latest"
  Write-Host "  Log file:   $logFile"
  Write-Host ""
  Write-Host "This will register a persistent Windows Scheduled Task that pulls new GitHub Releases and restarts the container."
  if (-not $Yes) {
    $ans = Read-Host "Allow DeltaRAG to install this background auto-update task? [y/N]"
    if ($ans -notin @("y", "Y", "yes", "YES")) {
      Write-Host "Cancelled. No scheduled task was installed."
      exit 0
    }
  }
  New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null
  $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argStr -WorkingDirectory $repoRoot
  $triggerLogon = New-ScheduledTaskTrigger -AtLogOn
  $triggerRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($triggerLogon, $triggerRepeat) -Settings $settings -Force | Out-Null
  Write-Host "Auto-update enabled via Windows Task Scheduler ($taskName)."
  exit 0
}

if ($AutoUpdateOnce) {
  New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null
  $latest = Get-LatestReleaseTag
  if (-not $latest) {
    Write-AutoLog "Failed to query latest GitHub release for $releaseRepo; will retry next cycle."
    exit 0
  }
  $cur = Get-CurrentDeployedVersion
  if ($cur -eq $latest) {
    Write-AutoLog "Up to date ($latest)."
    exit 0
  }
  Write-AutoLog "New release detected: $(if ($cur) { $cur } else { 'unknown' }) -> $latest. Upgrading ($mode)..."
  $Upgrade = $true
  $Version = $latest
}

function Test-Docker {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error "Docker is required. Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
  }
  docker info *> $null
  if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker daemon is not running. Start Docker Desktop and retry."
  }
}

Test-Docker

docker compose version *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker Compose v2 is required." }

if ($Upgrade) {
  $env:DELTARAG_IMAGE = "ghcr.io/deltarag-studio/deltarag:$Version"
  $NoBuild = $true
} elseif (Test-Path $imageState) {
  $env:DELTARAG_IMAGE = (Get-Content $imageState -Raw).Trim()
  $NoBuild = $true
}

$env:DELTARAG_APP_PORT = "$Port"
$env:DELTARAG_APP_BIND_HOST = $Bind
$env:DELTARAG_DATA_DIR = $DataDir
if ($Demo) {
  $env:DELTARAG_DEMO_DATA_DIR = $DataDir
  if ($Domain) { $env:DEMO_DOMAIN = $Domain }
}

function Invoke-Compose {
  $options = @("-f", $composeFile)
  if ($Full) { $options += @("--profile", "enterprise") }
  if ($Vllm) { $options += @("--profile", "vllm") }
  if ($Proxy) { $options += @("--profile", $Proxy) }
  & docker compose @options @args
  if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed with exit code $LASTEXITCODE." }
}

if ($Stop) {
  Write-Host "Stopping DeltaRAG ($mode mode)..."
  Invoke-Compose down
  Write-Host "Stopped. Data in $DataDir is preserved."
  exit 0
}

if ($Status) {
  Invoke-Compose ps
  exit 0
}

if ($Logs) {
  Invoke-Compose logs -f --tail 120
  exit 0
}

Write-Host $(if ($Full) {
  "Starting DeltaRAG with the enterprise stack (PostgreSQL/ParadeDB, Qdrant, RustFS, Redis)..."
} elseif ($Demo) {
  "Starting DeltaRAG in online demo mode (Lite + Mock, zero API cost)..."
} else {
  "Starting DeltaRAG in lightweight mode (single container, SQLite)..."
})

New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null

if ($Upgrade) {
  & docker pull $env:DELTARAG_IMAGE
  if ($LASTEXITCODE -ne 0) { throw "Failed to pull $($env:DELTARAG_IMAGE)." }
}

$upArgs = @("up", "-d", "--wait", "--wait-timeout", "180")
if ($NoBuild) { $upArgs += "--no-build" } else { $upArgs += "--build" }
Invoke-Compose @upArgs

if ($Upgrade) {
  Set-Content -Path $imageState -Value $env:DELTARAG_IMAGE -NoNewline
  $resolved = if ($Version -eq "latest") { (Get-CurrentDeployedVersion) } else { $Version }
  if ($resolved) { Set-Content -Path $versionState -Value $resolved -NoNewline }
}

Write-Host "DeltaRAG is ready on port $Port. Open http://localhost:$Port"
Write-Host "Mode: $mode | data: $DataDir"
if ($Demo) {
  Write-Host "Online Demo Mode enabled (zero-cost mock models, preloaded multi-version libraries, 1-click viewer entry)."
} elseif (-not $Full -and (Test-Path (Join-Path $dataDirAbs ".bootstrap-token"))) {
  Write-Host "For first-run registration, find the bootstrap token in $DataDir\.bootstrap-token."
}
