Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
  python -m pip install pyinstaller
}

python -m PyInstaller `
  --name ProductMonitorServer `
  --onefile `
  --clean `
  --add-data "index.html;." `
  --add-data "monitor_data.json;." `
  server.py

Write-Host ""
Write-Host "Build finished: $projectRoot\dist\ProductMonitorServer.exe"
Write-Host "Run it, then open http://127.0.0.1:8000"
