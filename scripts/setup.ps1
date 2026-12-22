# One-time setup on Windows (PowerShell). Run from the project folder:  .\scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

# Find a Python 3.11-3.13 interpreter (prefer the py launcher).
$pythonExe = $null; $pythonArgs = @()
foreach ($candidate in @("py -3.13", "py -3.12", "py -3.11", "python")) {
    $parts = @($candidate -split " ")
    $exe = $parts[0]; $extra = @($parts | Select-Object -Skip 1)
    try {
        $version = & $exe @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and "$version" -match "^3\.(11|12|13)$") { $pythonExe = $exe; $pythonArgs = $extra; break }
    } catch { }
}
if (-not $pythonExe) {
    Write-Host "ERROR: Python 3.11, 3.12 or 3.13 is required but was not found." -ForegroundColor Red
    Write-Host "Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then re-run this script."
    exit 1
}
Write-Host "Using Python $version ($pythonExe $($pythonArgs -join ' '))"

if (-not (Test-Path .venv\Scripts\python.exe)) {
    & $pythonExe @pythonArgs -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "ERROR: dependency installation failed (see messages above)." -ForegroundColor Red; exit 1 }

if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example - add your API keys there." }
else { Write-Host ".env already exists - left unchanged." }
Write-Host "Setup complete. Next: .\scripts\run_tests.ps1   then   .\scripts\start.ps1" -ForegroundColor Green
