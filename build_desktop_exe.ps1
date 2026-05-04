Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
  python -m pip install pyinstaller
}

python -c "import webview" 2>$null
if ($LASTEXITCODE -ne 0) {
  python -m pip install pywebview
}

python -m PyInstaller `
  --name PriceWatch `
  --onefile `
  --windowed `
  --clean `
  --add-data "index.html;." `
  --add-data "assets;assets" `
  --add-data "monitor_data.json;." `
  --hidden-import "webview.platforms.edgechromium" `
  desktop_app.py

Write-Host ""
Write-Host "Build finished: $projectRoot\dist\PriceWatch.exe"
Write-Host "Run it directly to open the desktop window."
