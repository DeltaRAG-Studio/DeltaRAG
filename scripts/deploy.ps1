# DeltaRAG one-command launcher for Windows PowerShell.
#
#   .\scripts\deploy.ps1                  # lightweight: API + Studio only, SQLite
#   .\scripts\deploy.ps1 -Full            # enterprise stack (PostgreSQL, Qdrant, RustFS, Redis)
#   .\scripts\deploy.ps1 -Port 9090
#   .\scripts\deploy.ps1 -Stop
#   .\scripts\deploy.ps1 -Status
#   .\scripts\deploy.ps1 -Logs
#
# Requires Docker Desktop with the WSL2 backend.
[CmdletBinding()]
param(
  [switch]$Full,
  [switch]$Vllm,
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
if ($Vllm -and -not $Full) { throw "-Vllm requires -Full." }
if (-not $DataDir) { $DataDir = if ($Full) { "./data" } else { "./data/lite" } }

$mode = if ($Full) { "full" } else { "lite" }
$composeFile = if ($Full) { "docker-compose.yml" } else { "docker-compose.lite.yml" }
$env:DELTARAG_APP_PORT = "$Port"
$env:DELTARAG_APP_BIND_HOST = $Bind
$env:DELTARAG_DATA_DIR = $DataDir

function Invoke-Compose {
  $options = @("-f", $composeFile)
  if ($Vllm) { $options += @("--profile", "vllm") }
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
} else {
  "Starting DeltaRAG in lightweight mode (single container, SQLite)..."
})

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

$upArgs = @("up", "-d", "--wait", "--wait-timeout", "180")
if (-not $NoBuild) { $upArgs += "--build" }
Invoke-Compose @upArgs
Write-Host "DeltaRAG is ready on port $Port. Open http://localhost:$Port"
Write-Host "Mode: $mode | data: $DataDir"
if (-not $Full -and (Test-Path (Join-Path $DataDir ".bootstrap-token"))) {
  Write-Host "For first-run registration, find the bootstrap token in $DataDir/.bootstrap-token."
}
