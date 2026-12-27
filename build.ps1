# Build a standalone adb-recon.exe (Windows). Output: dist\adb-recon.exe
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

python -m pip install --upgrade pyinstaller
python -m PyInstaller --noconfirm --clean "adb-recon.spec"

Write-Host ""
Write-Host "Built: $here\dist\adb-recon.exe" -ForegroundColor Green
