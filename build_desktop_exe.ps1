Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

function Fail-Build([string]$message) {
  throw $message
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

$distPath = Join-Path $projectRoot "dist"
$distMonitorDataPath = Join-Path $distPath "monitor_data.json"
$distLogsPath = Join-Path $distPath "logs"
$stagingRoot = Join-Path $projectRoot ".build-staging"
$stagingProjectRoot = Join-Path $stagingRoot "project"
$stagingIndexPath = Join-Path $stagingProjectRoot "index.html"
$stagingAssetsPath = Join-Path $stagingProjectRoot "assets"
$stagingMonitorDataPath = Join-Path $stagingProjectRoot "monitor_data.json"
$stagingEntryFile = Join-Path $stagingProjectRoot "desktop_app.py"
$runtimeBackupRoot = Join-Path $stagingRoot "runtime-backup"
$backupMonitorDataPath = Join-Path $runtimeBackupRoot "monitor_data.json"
$backupLogsPath = Join-Path $runtimeBackupRoot "logs"

function Reset-Directory([string]$path) {
  if (Test-Path $path) {
    Remove-Item -LiteralPath $path -Recurse -Force
  }
  New-Item -ItemType Directory -Path $path | Out-Null
}

function Copy-RequiredFilesToStaging() {
  $pathsToCopy = @(
    "desktop_app.py",
    "server.py",
    "models.py",
    "data_manager.py",
    "scraper.py",
    "index.html",
    "requirements.txt",
    "monitor_data.json",
    "assets"
  )

  foreach ($relativePath in $pathsToCopy) {
    $sourcePath = Join-Path $projectRoot $relativePath
    if (-not (Test-Path $sourcePath)) {
      Fail-Build "Missing required build asset: $sourcePath"
    }
    $destinationPath = Join-Path $stagingProjectRoot $relativePath
    $destinationDir = Split-Path -Parent $destinationPath
    if ($destinationDir -and -not (Test-Path $destinationDir)) {
      New-Item -ItemType Directory -Path $destinationDir -Force | Out-Null
    }
    Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Recurse -Force
  }
}

function Backup-RuntimeData() {
  if (Test-Path $runtimeBackupRoot) {
    Remove-Item -LiteralPath $runtimeBackupRoot -Recurse -Force
  }
  New-Item -ItemType Directory -Path $runtimeBackupRoot -Force | Out-Null

  $rootMonitorDataPath = Join-Path $projectRoot "monitor_data.json"
  $rootLogsPath = Join-Path $projectRoot "logs"

  if (Test-Path $distMonitorDataPath) {
    Copy-Item -LiteralPath $distMonitorDataPath -Destination $backupMonitorDataPath -Force
  }
  elseif (Test-Path $rootMonitorDataPath) {
    Copy-Item -LiteralPath $rootMonitorDataPath -Destination $backupMonitorDataPath -Force
  }

  if (Test-Path $distLogsPath) {
    Copy-Item -LiteralPath $distLogsPath -Destination $backupLogsPath -Recurse -Force
  }
  elseif (Test-Path $rootLogsPath) {
    Copy-Item -LiteralPath $rootLogsPath -Destination $backupLogsPath -Recurse -Force
  }
}

function Sync-RuntimeDataToDist() {
  if (-not (Test-Path $distPath)) {
    New-Item -ItemType Directory -Path $distPath | Out-Null
  }

  if (Test-Path $backupMonitorDataPath) {
    Copy-Item -LiteralPath $backupMonitorDataPath -Destination $distMonitorDataPath -Force
  }

  if (Test-Path $distLogsPath) {
    Remove-Item -LiteralPath $distLogsPath -Recurse -Force
  }

  if (Test-Path $backupLogsPath) {
    Copy-Item -LiteralPath $backupLogsPath -Destination $distLogsPath -Recurse -Force
  }
  else {
    New-Item -ItemType Directory -Path $distLogsPath | Out-Null
  }
}

$buildFailed = $false
$buildError = ""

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

  Write-Host "Preparing isolated build staging..." -ForegroundColor Cyan
  Reset-Directory $stagingRoot
  New-Item -ItemType Directory -Path $stagingProjectRoot -Force | Out-Null
  Copy-RequiredFilesToStaging
  Backup-RuntimeData

  Write-Host "Cleaning previous build output..." -ForegroundColor Cyan
  foreach ($path in @("build", "dist")) {
    $fullPath = Join-Path $projectRoot $path
    if (Test-Path $fullPath) {
      Remove-Item -LiteralPath $fullPath -Recurse -Force
    }
  }

  Write-Host "Building PriceWatch.exe..." -ForegroundColor Cyan
  Push-Location $stagingProjectRoot
  try {
    $pyInstallerArgs = @(
      "--name", "PriceWatch",
      "--onefile",
      "--windowed",
      "--clean",
      "--distpath", "$distPath",
      "--workpath", (Join-Path $stagingRoot "build"),
      "--specpath", $stagingRoot,
      "--add-data", "${stagingIndexPath};.",
      "--add-data", "${stagingAssetsPath};assets",
      "--add-data", "${stagingMonitorDataPath};.",
      "--hidden-import", "webview.platforms.edgechromium",
      "--hidden-import", "webview.platforms.winforms",
      "--exclude-module", "webview.platforms.android",
      "--exclude-module", "webview.platforms.cef",
      "--exclude-module", "webview.platforms.cocoa",
      "--exclude-module", "webview.platforms.gtk",
      "--exclude-module", "webview.platforms.mshtml",
      "--exclude-module", "webview.platforms.qt",
      "--exclude-module", "gi",
      "--exclude-module", "qtpy",
      "--exclude-module", "PyQt5",
      "--exclude-module", "PyQt6",
      "--exclude-module", "PySide2",
      "--exclude-module", "PySide6",
      "--exclude-module", "cefpython3",
      "--exclude-module", "tkinter",
      "--exclude-module", "numpy",
      "--exclude-module", "PIL",
      "--exclude-module", "cryptography",
      "--exclude-module", "bcrypt",
      "--exclude-module", "psutil",
      "--exclude-module", "yaml",
      "--exclude-module", "tornado",
      "--exclude-module", "pygments",
      "--exclude-module", "jinja2",
      "--exclude-module", "mako",
      "--exclude-module", "markupsafe",
      "--exclude-module", "charset_normalizer",
      "$stagingEntryFile"
    )

    python -m PyInstaller `
      @pyInstallerArgs
  }
  finally {
    Pop-Location
  }

  if ($LASTEXITCODE -ne 0) {
    Fail-Build "PyInstaller build failed."
  }

  $exePath = Join-Path $distPath "PriceWatch.exe"
  if (-not (Test-Path $exePath)) {
    Fail-Build "Build finished without generating: $exePath"
  }

  Sync-RuntimeDataToDist

  Write-Host ""
  Write-Host "Build finished: $exePath" -ForegroundColor Green
  Write-Host "Copied runtime data to: $distPath" -ForegroundColor Green
  Write-Host "Run it directly to open the desktop window."
}
catch {
  $buildFailed = $true
  $buildError = $_.Exception.Message
}
finally {
  if (Test-Path $stagingRoot) {
    Remove-Item -LiteralPath $stagingRoot -Recurse -Force
  }
}

if ($buildFailed) {
  Write-Host ""
  Write-Host $buildError -ForegroundColor Red
  exit 1
}
