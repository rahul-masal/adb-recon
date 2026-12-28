# adb-recon launcher (Windows PowerShell)
# Prefers a built exe in dist\, else runs the Python package.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$exe = Join-Path $here "dist\adb-recon.exe"
if (Test-Path $exe) {
    & $exe @args
    exit $LASTEXITCODE
}

$py = $null
foreach ($c in @("python", "py", "python3")) {
    if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break }
}
if (-not $py) { Write-Error "Python 3.8+ not found. Install it from python.org."; exit 1 }

$env:PYTHONPATH = "$here;$env:PYTHONPATH"
if ($py -eq "py") { & $py -3 -m adbrecon @args } else { & $py -m adbrecon @args }
exit $LASTEXITCODE
