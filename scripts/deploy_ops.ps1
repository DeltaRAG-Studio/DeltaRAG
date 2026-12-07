# Native PowerShell deployment helpers used by deploy.ps1.

function Invoke-Compose {
  $options = @()
  if (Test-Path ".env") { $options += @("--env-file", ".env") }
  if (Test-Path $deployEnv) { $options += @("--env-file", $deployEnv) }
  & docker compose @options @composeOptions @args
  if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed with exit code $LASTEXITCODE." }
}

function Test-Loopback([string]$Address) {
  return $Address -in @("127.0.0.1", "localhost", "::1", "[::1]")
}

function Protect-DeployFile([string]$File) {
  if ($env:OS -eq "Windows_NT") {
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = Get-Acl -LiteralPath $File
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) { $acl.RemoveAccessRuleAll($rule) }
    if ((Get-Item -LiteralPath $File).PSIsContainer) {
      $acl.SetAccessRule([Security.AccessControl.FileSystemAccessRule]::new($user, "FullControl", "ContainerInherit,ObjectInherit", "None", "Allow"))
    } else {
      $acl.SetAccessRule([Security.AccessControl.FileSystemAccessRule]::new($user, "FullControl", "Allow"))
    }
    Set-Acl -LiteralPath $File -AclObject $acl
  } else {
    $modeBits = if ((Get-Item -LiteralPath $File).PSIsContainer) { "700" } else { "600" }
    & chmod $modeBits $File
    if ($LASTEXITCODE -ne 0) { throw "Cannot protect $File." }
  }
}

function Initialize-PublicSecrets {
  $stored = @{}
  if (Test-Path $deployEnv) {
    Protect-DeployFile $deployEnv
    foreach ($line in (Get-Content -LiteralPath $deployEnv)) {
      if ($line -match '^\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*?)\s*(?:\s+#.*)?$') {
        $stored[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
      }
    }
  } else {
    New-Item -Type File -Path $deployEnv | Out-Null
    Protect-DeployFile $deployEnv
  }
  $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
  try {
    foreach ($secret in @("POSTGRES_PASSWORD", "RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY", "REDIS_PASSWORD", "DELTARAG_BOOTSTRAP_TOKEN")) {
      $provided = [Environment]::GetEnvironmentVariable($secret)
      if ($provided -in @("deltarag", "deltaragsecret")) { throw "Supply a strong $secret before public deployment." }
      if ($provided) { continue }
      Remove-Item -Path ("Env:" + $secret) -ErrorAction SilentlyContinue
      if ($stored[$secret] -and $stored[$secret] -notin @("deltarag", "deltaragsecret")) { continue }
      $bytes = New-Object byte[] 24
      $rng.GetBytes($bytes)
      $random = ([BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
      Add-Content -Encoding ascii -LiteralPath $deployEnv -Value ([Environment]::NewLine + "$secret=$random")
    }
  } finally { $rng.Dispose() }
}

function Test-StartPreflight {
  if (-not (Invoke-Compose ps -a -q app)) {
    $ports = @($Port)
    if ($Proxy) {
      $ports = @(if ($env:DELTARAG_HTTP_PORT) { [int]$env:DELTARAG_HTTP_PORT } else { 80 })
      if ($Proxy -eq "caddy") { $ports += $(if ($env:DELTARAG_HTTPS_PORT) { [int]$env:DELTARAG_HTTPS_PORT } else { 443 }) }
    }
    $inUse = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
    foreach ($requested in $ports) {
      if ($requested -in $inUse) { throw "TCP port $requested is already in use. Choose an available port." }
    }
  }
  $disk = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dataDirAbs))
  if ($disk.IsReady -and $disk.AvailableFreeSpace -lt 2GB) {
    Write-Warning "Less than 2 GB is free on the deployment drive."
  }
}

function Confirm-PublicPostgres {
  if ($publicDeployment -and $backing -contains "paradedb") {
    try {
      Invoke-Compose exec -T paradedb sh -ec 'PGPASSWORD=$POSTGRES_PASSWORD psql -w -qAt -h 127.0.0.1 -U $POSTGRES_USER -d $POSTGRES_DB -c SELECT\ 1 >/dev/null'
    } catch {
      throw "PostgreSQL rejected the configured password. Rotate the existing volume credentials before public deployment."
    }
  }
}

function Copy-SqliteSnapshot([string]$Source, [string]$Destination) {
  $src = Split-Path -Parent $Source
  $dst = Split-Path -Parent $Destination
  $sqliteScript = Join-Path $PSScriptRoot "deploy_sqlite.py"
  $snapshotArgs = @("-v", "${sqliteScript}:/app/deploy_sqlite.py:ro", "-v", "${src}:/snapshot-src", "-v", "${dst}:/snapshot-dst", "app", "/app/deploy_sqlite.py")
  $snapshotArgs += "/snapshot-src/$(Split-Path -Leaf $Source)", "/snapshot-dst/$(Split-Path -Leaf $Destination)"
  Invoke-Compose run --rm --no-deps -T --entrypoint python @snapshotArgs
}

function New-DeploymentBackup {
  $parent = Join-Path $dataDirAbs "backups"
  $stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
  $name = "$stamp-$([Guid]::NewGuid().ToString('N').Substring(0, 8))"
  $staged = Join-Path $parent ".$name"
  New-Item -Force -Type Directory -Path $staged | Out-Null
  Protect-DeployFile $staged
  try {
    if ($postgres -and ($mode -eq "full" -or (Test-Path $componentState))) {
      Invoke-Compose up -d --no-deps --wait paradedb
      $remote = "/tmp/deltarag-$name.dump"
      try {
        Invoke-Compose exec -T paradedb sh -ec 'pg_dump -Fc -U $POSTGRES_USER -d $POSTGRES_DB -f $1' dump $remote
        Invoke-Compose cp "paradedb:$remote" (Join-Path $staged "deltarag.dump")
      } finally { Invoke-Compose exec -T paradedb rm -f $remote }
    } else {
      Copy-SqliteSnapshot (Join-Path $dataDirAbs "deltarag.db") (Join-Path $staged "deltarag.db")
    }
    $blobs = Join-Path $dataDirAbs "blobs"
    if (Test-Path $blobs) { Copy-Item -Recurse -LiteralPath $blobs -Destination $staged }
    if ($backing -contains "rustfs" -and (Invoke-Compose ps -q rustfs)) {
      $objects = Join-Path $staged "rustfs"
      New-Item -Type Directory -Path $objects | Out-Null
      Invoke-Compose cp "rustfs:/data/." $objects
    }
    $final = Join-Path $parent $name
    Move-Item -LiteralPath $staged -Destination $final
    Write-Host "Backup saved to $final"
  } finally {
    if (Test-Path $staged) { Remove-Item -Recurse -Force -LiteralPath $staged }
  }
}

function Restore-DeploymentBackup {
  $isPostgres = $postgres -and ($mode -eq "full" -or (Test-Path $componentState))
  $name = if ($isPostgres) { "deltarag.dump" } else { "deltarag.db" }
  $snapshot = Join-Path $Restore $name
  if (-not (Test-Path -LiteralPath $snapshot -PathType Leaf)) { throw "The backup is missing $name." }
  New-Item -Type Directory -Force -Path $dataDirAbs | Out-Null
  $objects = Join-Path $Restore "rustfs"
  if ((Test-Path $objects) -and $backing -notcontains "rustfs") { throw "Enable rustfs to restore this backup." }
  if ($isPostgres -or (Test-Path (Join-Path $dataDirAbs "deltarag.db"))) { New-DeploymentBackup }
  Invoke-Compose stop app
  if ($isPostgres) {
    $remote = "/tmp/deltarag-restore-$([Guid]::NewGuid().ToString('N')).dump"
    try {
      Invoke-Compose cp $snapshot "paradedb:$remote"
      Invoke-Compose exec -T paradedb sh -ec 'pg_restore --clean --if-exists --single-transaction --exit-on-error -U $POSTGRES_USER -d $POSTGRES_DB $1' restore $remote
    } finally { Invoke-Compose exec -T paradedb rm -f $remote }
  } else {
    $staged = Join-Path $dataDirAbs ".restore-$([Guid]::NewGuid().ToString('N'))"
    try {
      Copy-SqliteSnapshot $snapshot $staged
      Remove-Item -Force -LiteralPath (Join-Path $dataDirAbs "deltarag.db-wal"), (Join-Path $dataDirAbs "deltarag.db-shm") -ErrorAction SilentlyContinue
      Move-Item -Force -LiteralPath $staged -Destination (Join-Path $dataDirAbs "deltarag.db")
    } finally { if (Test-Path $staged) { Remove-Item -Force -LiteralPath $staged } }
  }
  $blobs = Join-Path $Restore "blobs"
  if (Test-Path $blobs) {
    $destination = Join-Path $dataDirAbs "blobs"
    New-Item -Type Directory -Force -Path $destination | Out-Null
    Get-ChildItem -Force -LiteralPath $blobs | Copy-Item -Recurse -Force -Destination $destination
  }
  if (Test-Path $objects) {
    Invoke-Compose up -d --no-deps rustfs
    Invoke-Compose stop rustfs
    Invoke-Compose cp "${objects}/." "rustfs:/data"
  }
  Start-DeltaRag "--no-build"
  Write-Host "Restored data from $Restore."
}

function Update-DeltaRagImage {
  $container = Invoke-Compose ps -a -q app
  $previous = $null
  if ($container) {
    $previous = docker inspect --format '{{.Image}}' $container
    if ($LASTEXITCODE -ne 0) { throw "Cannot identify the current app image." }
  } elseif (Test-Path $imageState) {
    $previous = (Get-Content $imageState -Raw).Trim()
  } elseif (Test-Path $versionState) {
    $previous = "ghcr.io/deltarag-studio/deltarag:$((Get-Content $versionState -Raw).Trim())"
  }
  if ($container -or (Test-Path (Join-Path $dataDirAbs "deltarag.db")) -or
      ($postgres -and (Invoke-Compose ps -a -q paradedb))) {
    $target = $env:DELTARAG_IMAGE
    $env:DELTARAG_IMAGE = $previous
    try { New-DeploymentBackup } finally { $env:DELTARAG_IMAGE = $target }
  }
  $target = $env:DELTARAG_IMAGE
  & docker pull $target
  if ($LASTEXITCODE -ne 0) { throw "Failed to pull $target." }
  if ($env:DELTARAG_DOCLING_SERVE_IMAGE) {
    & docker pull $env:DELTARAG_DOCLING_SERVE_IMAGE
    if ($LASTEXITCODE -ne 0) { throw "Failed to pull $($env:DELTARAG_DOCLING_SERVE_IMAGE)." }
  }
  try {
    Start-Or-Migrate "--no-build"
  } catch {
    if ($previous) {
      Write-Warning "Upgrade failed. Restarting previous image $previous."
      $env:DELTARAG_IMAGE = $previous
      try {
        Invoke-Compose up -d --no-deps --no-build --pull never --wait --wait-timeout 180 app
      } catch {
        Write-Warning "Rollback failed. The pre-upgrade backup is in $dataDirAbs/backups."
      } finally { $env:DELTARAG_IMAGE = $target }
    }
    throw
  }
  $recorded = $target
  if ($Version -eq "latest" -and ($newContainer = Invoke-Compose ps -q app)) {
    $digest = docker inspect --format '{{.Image}}' $newContainer
    if ($LASTEXITCODE -eq 0 -and $digest) { $recorded = $digest }
  }
  Set-Content -Encoding ascii -Path $imageState -Value $recorded
  $resolved = if ($Version -eq "latest") {
    try { Invoke-Compose exec -T app python -c 'from deltarag import __version__; print(chr(118) + __version__)' }
    catch { $null }
  } else { $Version }
  if ($resolved -match '^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$') {
    Set-Content -Encoding ascii -Path $versionState -Value $resolved
  } else {
    Remove-Item -LiteralPath $versionState -ErrorAction SilentlyContinue
  }
}

function Remove-DeltaRag {
  if (-not $PurgeData) {
    Invoke-Compose down --remove-orphans
    Write-Host "Uninstalled. Data in $dataDirAbs and named Docker volumes are preserved."
    return
  }
  $directory = Get-Item -LiteralPath $dataDirAbs
  $target = $directory.FullName
  $prefix = $target.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
  if ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint -or
      $target -eq $HOME -or $target -eq [IO.Path]::GetPathRoot($target) -or
      ($repoRoot + [IO.Path]::DirectorySeparatorChar).StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Cannot purge this data path."
  }
  if (-not $Yes -and (Read-Host "This permanently deletes $target and the Docker volumes. Type purge to continue") -cne "purge") {
    throw "Uninstall cancelled."
  }
  Invoke-Compose down --remove-orphans --volumes
  Remove-Item -Force -Recurse -LiteralPath $target
  Write-Host "Uninstalled and deleted data and named volumes."
}
