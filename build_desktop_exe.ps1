Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

function Fail-Build([string]$message) {
  Write-Host ""
  Write-Host $message -ForegroundColor Red
  exit 1
}

function Ensure-Command([string]$commandName) {
  if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) {
    Fail-Build "Missing required command: $commandName"
  }
}

Ensure-Command "python"

$entryFile = Join-Path $projectRoot "desktop_app.py"
if (-not (Test-Path $entryFile)) {
  Fail-Build "Missing entry file: $entryFile"
}

$backupRoot = Join-Path $projectRoot ".build-backup"
$monitorDataPath = Join-Path $projectRoot "monitor_data.json"
$logsPath = Join-Path $projectRoot "logs"
$monitorDataBackupPath = Join-Path $backupRoot "monitor_data.json"
$logsBackupPath = Join-Path $backupRoot "logs"

function Backup-BuildData() {
  if (Test-Path $backupRoot) {
    Remove-Item -LiteralPath $backupRoot -Recurse -Force
  }
  New-Item -ItemType Directory -Path $backupRoot | Out-Null

  if (Test-Path $monitorDataPath) {
    Copy-Item -LiteralPath $monitorDataPath -Destination $monitorDataBackupPath -Force
  }

  if (Test-Path $logsPath) {
    Copy-Item -LiteralPath $logsPath -Destination $logsBackupPath -Recurse -Force
  }
}

function Restore-BuildData() {
  if (Test-Path $monitorDataBackupPath) {
    Copy-Item -LiteralPath $monitorDataBackupPath -Destination $monitorDataPath -Force
  }

  if (Test-Path $logsBackupPath) {
    if (Test-Path $logsPath) {
      Remove-Item -LiteralPath $logsPath -Recurse -Force
    }
    Copy-Item -LiteralPath $logsBackupPath -Destination $logsPath -Recurse -Force
  }

  if (Test-Path $backupRoot) {
    Remove-Item -LiteralPath $backupRoot -Recurse -Force
  }
}

$requiredPaths = @(
  "index.html",
  "settings.html",
  "assets",
  "monitor_data.json"
)

foreach ($path in $requiredPaths) {
  $fullPath = Join-Path $projectRoot $path
  if (-not (Test-Path $fullPath)) {
    Fail-Build "Missing required build asset: $fullPath"
  }
}

Backup-BuildData

try {
  Write-Host "Ensuring packaging dependencies..." -ForegroundColor Cyan
  python -m pip install --upgrade pip
  if ($LASTEXITCODE -ne 0) {
    Fail-Build "Failed to upgrade pip."
  }

  python -m pip install -r requirements.txt pyinstaller
  if ($LASTEXITCODE -ne 0) {
    Fail-Build "Failed to install build dependencies."
  }

  Write-Host "Cleaning previous build output..." -ForegroundColor Cyan
  foreach ($path in @("build", "dist")) {
    $fullPath = Join-Path $projectRoot $path
    if (Test-Path $fullPath) {
      Remove-Item -LiteralPath $fullPath -Recurse -Force
    }
  }

  Write-Host "Building PriceWatch.exe..." -ForegroundColor Cyan
  python -m PyInstaller `
    --name PriceWatch `
    --onefile `
    --windowed `
    --clean `
    --add-data "index.html;." `
    --add-data "settings.html;." `
    --add-data "assets;assets" `
    --add-data "monitor_data.json;." `
    --hidden-import "webview.platforms.edgechromium" `
    desktop_app.py

  if ($LASTEXITCODE -ne 0) {
    Fail-Build "PyInstaller build failed."
  }

  $exePath = Join-Path $projectRoot "dist\\PriceWatch.exe"
  if (-not (Test-Path $exePath)) {
    Fail-Build "Build finished without generating: $exePath"
  }

  Write-Host ""
  Write-Host "Build finished: $exePath" -ForegroundColor Green
  Write-Host "Run it directly to open the desktop window."
}
finally {
  Restore-BuildData
}
