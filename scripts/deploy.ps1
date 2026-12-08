# DeltaRAG one-command launcher for Windows PowerShell.
#
#   .\scripts\deploy.ps1                  # lightweight: API + Studio only, SQLite
#   .\scripts\deploy.ps1 -Demo            # online demo sandbox: Lite + Mock, zero API cost
#   .\scripts\deploy.ps1 -Demo -Proxy nginx
#   .\scripts\deploy.ps1 -Full            # enterprise stack (PostgreSQL, Qdrant, RustFS, Redis)
#   .\scripts\deploy.ps1 -Upgrade         # upgrade in place to latest GHCR image
#   .\scripts\deploy.ps1 -AutoUpdate      # poll GitHub Releases every 60 min via Task Scheduler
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
  [string]$Domain = $env:DELTARAG_DOMAIN,
  [switch]$Full,
  [switch]$Vllm,
  [switch]$Ollama,
  [switch]$Plan,
  [switch]$LiteToFull,
  [string]$Components,
  [switch]$Backup,
  [string]$Restore,
  [switch]$Uninstall,
  [switch]$PurgeData,
  [switch]$Upgrade,
  [string]$Version = "latest",
  [switch]$AutoUpdate,
  [switch]$DisableAutoUpdate,
  [switch]$AutoUpdateStatus,
  [switch]$AutoUpdateOnce,
  [ValidateRange(1, 1440)][int]$IntervalMinutes = 60,
  [switch]$Yes,
  [ValidateRange(1, 65535)][int]$Port = $(if ($env:DELTARAG_APP_PORT) { $env:DELTARAG_APP_PORT } else { 18080 }),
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
if ($LiteToFull -and ($Demo -or $Full -or $Stop -or $Status -or $Logs -or $Backup -or $Restore -or $Uninstall)) {
  throw "-LiteToFull starts an existing Lite deployment with selected Full components."
}
if ($Components -and -not ($Full -or $LiteToFull)) { throw "-Components requires -Full or -LiteToFull." }
if ($PurgeData -and -not $Uninstall) { throw "-PurgeData requires -Uninstall." }
if ($Demo -and -not $Domain) { $Domain = $env:DEMO_DOMAIN }
if ($Domain -and $Domain -notmatch '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]*[a-z0-9])?$') {
  throw "-Domain requires a hostname such as rag.example.com."
}
if ($Restore) { $Restore = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Restore) }
if ($Upgrade -and ($Version -notmatch '^(latest|v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?)$')) {
  throw "Supply 'latest' or a published version tag such as v0.2.5."
}
if (-not $DataDir) {
  $DataDir = if ($Full) { "./data" } elseif ($Demo -and $env:DELTARAG_DEMO_DATA_DIR) { $env:DELTARAG_DEMO_DATA_DIR } elseif ($Demo) { "./data/demo" } else { "./data/lite" }
}
$dataDirAbs = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDir)
$mode = if ($Full) { "full" } elseif ($Demo) { "demo" } else { "lite" }
$composeFile = if ($Full) { "docker-compose.yml" } elseif ($Demo) { "docker-compose.demo.yml" } else { "docker-compose.lite.yml" }
$originalMode = $mode
$componentState = Join-Path $dataDirAbs ".deployment-components"
$pendingState = "$componentState.pending"
$deployEnv = Join-Path $dataDirAbs ".env.deploy"
$failedTags = Join-Path $dataDirAbs ".autoupdate-failed"
$latest = $null
$failureCount = 0
. (Join-Path $PSScriptRoot "deploy_ops.ps1")
$imageState = Join-Path $dataDirAbs ".deployment-image"
$versionState = Join-Path $dataDirAbs ".deployment-version"
$logFile = Join-Path $dataDirAbs "autoupdate.log"
$lockFile = Join-Path $dataDirAbs ".autoupdate.lock"
$releaseRepo = if ($env:DELTARAG_RELEASE_REPO) { $env:DELTARAG_RELEASE_REPO } else { "DeltaRAG-Studio/DeltaRAG" }
$doclingServeImage = "ghcr.io/docling-project/docling-serve:v1.41.0"
$slug = ("$mode-" + ($DataDir -replace '^\./', '')).ToLowerInvariant() -replace '[^a-z0-9]+', '-' -replace '^-|-$', ''
$taskName = "DeltaRAG-AutoUpdate-$slug"

if ($LiteToFull -and -not $Components) { $Components = "postgres,qdrant,rustfs,redis" }
if ($LiteToFull) {
  if ($Ollama -and $Components.Split(",") -notcontains "ollama") { $Components += ",ollama" }
  if ($Vllm -and $Components.Split(",") -notcontains "vllm") { $Components += ",vllm" }
  foreach ($statePath in @($componentState, $pendingState)) {
    if ((Test-Path $statePath) -and (Get-Content $statePath -Raw).Trim() -ne $Components) {
      throw "Use the original component selection to resume a Lite transition."
    }
  }
}
if (-not $Demo -and -not $Components -and (Test-Path $componentState)) {
  $Components = (Get-Content $componentState -Raw).Trim()
}
if ($originalMode -eq "lite" -and $Components) {
  $mode = "transition"
  $composeFile = "docker-compose.yml"
}
if ($originalMode -eq "lite" -and (Test-Path $pendingState) -and
    -not ($LiteToFull -or $Stop -or $Status -or $Logs -or $Backup -or $Restore -or $Uninstall)) {
  throw "Resume the pending migration with -LiteToFull and its original components."
}
$backing = @()
$postgres = $Full.IsPresent
$buildTarget = "runtime"
$useDocling = $false
if ($Components) {
  foreach ($component in $Components.Split(",")) {
    switch ($component) {
      "postgres" { $postgres = $true }
      "qdrant" { $postgres = $true; $backing += "qdrant" }
      "rustfs" { $backing += "rustfs" }
      "redis" { $backing += "redis" }
      "vllm" { $Vllm = $true }
      "ollama" { $Ollama = $true }
      "docling" { $useDocling = $true }
      default { throw "Unknown component: $component" }
    }
  }
  if ($Full -and $Components.Split(",") -notcontains "postgres" -and $backing -notcontains "qdrant") {
    throw "-Full -Components requires postgres."
  }
  if ($postgres) { $backing = @("paradedb") + $backing }
  if ($useDocling) { $backing += "docling" }
} elseif ($Full) {
  $backing = @("paradedb", "qdrant", "rustfs", "redis")
}
if ($useDocling) {
  $env:DELTARAG_DOCLING_SERVE_URL = "http://docling:5001"
  $env:DELTARAG_DOCLING_SERVE_IMAGE = $doclingServeImage
} else {
  Remove-Item Env:DELTARAG_DOCLING_SERVE_URL -ErrorAction SilentlyContinue
  Remove-Item Env:DELTARAG_DOCLING_SERVE_IMAGE -ErrorAction SilentlyContinue
}
$recordedImage = if (Test-Path $imageState) { (Get-Content $imageState -Raw).Trim() }
if ($Demo -and ($Ollama -or $Vllm)) { throw "Demo mode uses mock models." }
if ($Vllm -and $mode -eq "lite") { throw "-Vllm requires -Full or -LiteToFull." }
if ($Vllm) { $backing += @("vllm-embedding", "vllm-reranker", "vllm-llm") }
if ($Ollama) { $backing += "ollama" }
if ($Components) {
  $env:DELTARAG_TRANSITION_STORAGE = if ($postgres) { "postgres" } else { "sqlite" }
  $env:DELTARAG_VECTOR_BACKEND = if ($backing -contains "qdrant") { "qdrant" } else { "embedded" }
  $env:DELTARAG_OBJECT_STORE = if ($backing -contains "rustfs") { "rustfs_s3" } else { "local" }
  $env:DELTARAG_CACHE_BACKEND = if ($backing -contains "redis") { "redis" } else { "memory" }
}


function Write-AutoLog([string]$Message) {
  New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null
  $stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  $line = "[$stamp] $Message"
  Add-Content -Path $logFile -Value $line
  Write-Host $line
}

function Get-LatestReleaseTag {
  try {
    $releaseApi = if ($env:DELTARAG_RELEASE_API_URL) { $env:DELTARAG_RELEASE_API_URL } else { "https://api.github.com/repos/$releaseRepo/releases/latest" }
    $resp = Invoke-RestMethod -Uri $releaseApi -Headers @{ "User-Agent" = "DeltaRAG-Deploy/1.0" } -TimeoutSec 15
    $tag = [string]$resp.tag_name
    if ($tag -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') { return $tag }
  } catch { }
  return $null
}

# Return true when $Left is strictly newer than $Right.
# Numeric components decide first. A stable release outranks prereleases of the
# same base. Two prereleases of the same base are not newer, so a pinned
# prerelease is left in place instead of being moved sideways or backwards.
function Test-ReleaseTagIsNewer([string]$Left, [string]$Right) {
  $leftBase = $Left -replace '^v', ''
  $rightBase = $Right -replace '^v', ''
  $leftPre = ""
  $rightPre = ""
  if ($leftBase -match '^(?<base>[^-]+)-(?<pre>.+)$') {
    $leftPre = $Matches['pre']
    $leftBase = $Matches['base']
  }
  if ($rightBase -match '^(?<base>[^-]+)-(?<pre>.+)$') {
    $rightPre = $Matches['pre']
    $rightBase = $Matches['base']
  }
  $leftParts = $leftBase.Split('.')
  $rightParts = $rightBase.Split('.')
  for ($i = 0; $i -lt 3; $i++) {
    $leftPart = if ($i -lt $leftParts.Length) { $leftParts[$i] } else { "0" }
    $rightPart = if ($i -lt $rightParts.Length) { $rightParts[$i] } else { "0" }
    if ($leftPart -notmatch '^\d+$' -or $rightPart -notmatch '^\d+$') { continue }
    if ([int]$leftPart -gt [int]$rightPart) { return $true }
    if ([int]$leftPart -lt [int]$rightPart) { return $false }
  }
  if (-not $leftPre -and $rightPre) { return $true }
  return $false
}

function Get-CurrentDeployedVersion {
  if (Test-Path $versionState) {
    $v = (Get-Content $versionState -Raw).Trim()
    if ($v -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') { return $v }
  }
  if (Test-Path $imageState) {
    $img = (Get-Content $imageState -Raw).Trim()
    $img = $img -replace '-docling$', ''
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
  if ($Ollama) { $parts += "-Ollama" }
  if ($Full -and $Components) { $parts += @("-Components", $Components) }
  if ($Demo) { $parts += "-Demo" }
  if ($Proxy) { $parts += @("-Proxy", $Proxy) }
  if ($Domain) { $parts += @("-Domain", "`"$Domain`"") }
  $parts += @("-Port", "$Port", "-Bind", "`"$Bind`"", "-DataDir", "`"$dataDirAbs`"", "-AutoUpdateOnce")
  return ($parts -join " ")
}

if ($Plan) {
  $services = @("app") + $backing
  if ($Proxy) { $services += $Proxy }
  $plannedImage = if ($Upgrade) { "ghcr.io/deltarag-studio/deltarag:$Version" }
    elseif ($recordedImage) { $recordedImage }
    else { "local build" }
  $plannedDocling = if ($useDocling) { $doclingServeImage } else { "" }
  Write-Output "mode=$mode" "data=$DataDir" "services=$($services -join ' ')" "image=$plannedImage" "proxy=$Proxy" "domain=$Domain"
  Write-Output "build_target=$buildTarget"
  Write-Output "docling_image=$plannedDocling"
  if ($AutoUpdate) {
    Write-Output "action=auto-update" "interval=${IntervalMinutes}m" "scheduler=task-scheduler" "command=$(Get-TickArgs)"
  } elseif ($AutoUpdateOnce) {
    Write-Output "action=auto-update-once"
  }
  exit 0
}

if ($Vllm -and -not ($Stop -or $Status -or $Logs -or $Backup -or $Restore -or $Uninstall -or $AutoUpdateStatus -or $DisableAutoUpdate -or $AutoUpdate)) {
  $architecture = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
  if ($architecture -eq "Arm64" -or $env:OS -ne "Windows_NT" -or -not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    throw "vLLM requires a supported NVIDIA GPU host. Use -Ollama on this host."
  }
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
  try { $updateLock = [IO.File]::Open($lockFile, "OpenOrCreate", "ReadWrite", "None") }
  catch [System.IO.IOException] { Write-AutoLog "Another update is already running."; exit 0 }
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
  if ($cur -and -not (Test-ReleaseTagIsNewer -Left $latest -Right $cur)) {
    Write-AutoLog "Holding at $cur; latest release $latest is not newer."
    exit 0
  }
  if (Test-Path $failedTags) {
    $failureCount = @(Get-Content $failedTags | Where-Object { $_ -eq $latest }).Count
  }
  if ($failureCount -ge 3) {
    Write-AutoLog "Skipping $latest after three failed upgrades."
    exit 0
  }
  Write-AutoLog "New release detected: $(if ($cur) { $cur } else { 'unknown' }) -> $latest. Upgrading ($mode)..."
  $Upgrade = $true
  $Version = $latest
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "Install Docker Desktop." }
docker compose version *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker Compose v2 is required." }
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw "Cannot reach the Docker daemon. Start Docker Desktop and retry." }

$env:DELTARAG_BUILD_TARGET = $buildTarget
if ($Upgrade) {
  $env:DELTARAG_IMAGE = "ghcr.io/deltarag-studio/deltarag:$Version"
  $NoBuild = $true
} elseif ($recordedImage) {
  $env:DELTARAG_IMAGE = $recordedImage
  $NoBuild = $true
}

$env:DELTARAG_APP_PORT = "$Port"
$env:DELTARAG_APP_BIND_HOST = if ($Bind -eq "localhost") { "127.0.0.1" }
  elseif ($Bind.Contains(":") -and -not $Bind.StartsWith("[")) { "[$Bind]" } else { $Bind }
$env:DELTARAG_DATA_DIR = $dataDirAbs
if ($Demo) { $env:DELTARAG_DEMO_DATA_DIR = $dataDirAbs }
if ($Domain -or $Proxy -eq "caddy") { $env:DELTARAG_COOKIE_SECURE = "true" }

$composeOptions = @("-f", $composeFile)
if ($mode -eq "transition") {
  $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { "deltarag-lite" }
  $composeOptions = @("-p", $project) + $composeOptions + @("-f", "docker-compose.transition.yml")
}
if ($composeFile -eq "docker-compose.yml") {
  $composeOptions += @("--profile", "enterprise", "--profile", "vllm", "--profile", "ollama")
} elseif ($Ollama) {
  $composeOptions += @("-f", "docker-compose.ollama.yml", "--profile", "ollama")
}
if ($Proxy) {
  $composeOptions += @("-f", "docker-compose.proxy.yml", "--profile", $Proxy)
  $env:DELTARAG_DOMAIN = if ($Domain) { $Domain } else { "localhost" }
  if (-not $env:DELTARAG_PROXY_BIND_HOST) {
    $env:DELTARAG_PROXY_BIND_HOST = if ($Domain -and (Test-Loopback $Bind)) { "0.0.0.0" } else { $env:DELTARAG_APP_BIND_HOST }
  }
  if ($Demo -and $Proxy -eq "nginx") { $env:DELTARAG_NGINX_CONFIG = "./deploy/demo/nginx.conf" }
}

function Start-DeltaRag([string]$BuildFlag) {
  if ($backing.Count) { Invoke-Compose up -d --no-deps --wait --wait-timeout 180 @backing }
  Confirm-PublicPostgres
  Invoke-Compose up -d --no-deps $BuildFlag --wait --wait-timeout 180 app
  if ($Proxy) { Invoke-Compose up -d --no-deps --wait --wait-timeout 180 $Proxy }
}

function Start-Or-Migrate([string]$BuildFlag) {
  if ($LiteToFull -and -not (Test-Path $componentState)) {
    if (-not (Test-Path (Join-Path $dataDirAbs "deltarag.db"))) { throw "No Lite database in $dataDirAbs." }
    if ($BuildFlag -eq "--build") { Invoke-Compose build app }
    if ($backing.Count) { Invoke-Compose up -d --no-deps --wait --wait-timeout 180 @backing }
    Confirm-PublicPostgres
    Set-Content -Encoding ascii -Path $pendingState -Value $Components
    Invoke-Compose stop app
    Invoke-Compose run --rm --no-deps -T --entrypoint python -v "${PSScriptRoot}/migrate_lite.py:/app/migrate_lite.py:ro" app /app/migrate_lite.py
    Start-DeltaRag "--no-build"
    Move-Item -Force $pendingState $componentState
  } else {
    Start-DeltaRag $BuildFlag
  }
}

if ($env:DELTARAG_INTERNAL_BIND_HOST -and -not (Test-Loopback $env:DELTARAG_INTERNAL_BIND_HOST)) {
  throw "DELTARAG_INTERNAL_BIND_HOST must keep backing services on loopback."
}
if (-not $env:DELTARAG_INTERNAL_BIND_HOST) { $env:DELTARAG_INTERNAL_BIND_HOST = "127.0.0.1" }
if ($env:DELTARAG_INTERNAL_BIND_HOST -eq "localhost") { $env:DELTARAG_INTERNAL_BIND_HOST = "127.0.0.1" }
if ($env:DELTARAG_INTERNAL_BIND_HOST -eq "::1") { $env:DELTARAG_INTERNAL_BIND_HOST = "[::1]" }
$publicDeployment = -not (Test-Loopback $Bind) -or $Domain -or ($Proxy -and -not (Test-Loopback $env:DELTARAG_PROXY_BIND_HOST))

if ($Stop) { Invoke-Compose down; Write-Host "Data in $dataDirAbs is preserved."; exit 0 }
if ($Status) { Invoke-Compose ps; exit 0 }
if ($Logs) { Invoke-Compose logs -f --tail 120; exit 0 }
if ($Uninstall) {
  Remove-DeltaRag
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  exit 0
}
if ($Backup) { New-DeploymentBackup; exit 0 }
if ($Restore) {
  New-Item -Type Directory -Force -Path $dataDirAbs | Out-Null
  if ($publicDeployment) { Initialize-PublicSecrets }
  Test-StartPreflight
  Restore-DeploymentBackup
  exit 0
}

New-Item -ItemType Directory -Force -Path $dataDirAbs | Out-Null
if ($publicDeployment) { Initialize-PublicSecrets }
Test-StartPreflight

try {
  if ($Upgrade) { Update-DeltaRagImage } else {
    Start-Or-Migrate $(if ($NoBuild) { "--no-build" } else { "--build" })
  }
} catch {
  if ($latest) {
    Add-Content -Path $failedTags -Value $latest
    Write-AutoLog "Upgrade to $latest failed (attempt $($failureCount + 1)/3)."
  }
  throw
}
if ($Full -and $Components) { Set-Content -Encoding ascii -Path $componentState -Value $Components }

if ($Proxy -eq "caddy") {
  Write-Host "DeltaRAG is ready. Open https://$env:DELTARAG_DOMAIN."
} elseif ($Proxy -eq "nginx") {
  Write-Host "DeltaRAG is ready behind Nginx."
} else {
  Write-Host "DeltaRAG is ready on port $Port. Open http://localhost:$Port"
}
Write-Host "Mode: $mode | data: $dataDirAbs"
if (-not $Demo -and (Test-Path $deployEnv)) {
  Write-Host "For first-run registration, find DELTARAG_BOOTSTRAP_TOKEN in $deployEnv."
} elseif (-not $Demo -and (Test-Path (Join-Path $dataDirAbs ".bootstrap-token"))) {
  Write-Host "For first-run registration, find the bootstrap token in $dataDirAbs/.bootstrap-token."
}
