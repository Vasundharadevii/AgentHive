# Starts the FastAPI backend (port 8000) and Streamlit frontend (port 8501) in two windows.
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Virtual environment not found. Run .\scripts\setup.ps1 first." -ForegroundColor Red
    exit 1
}
$root = Get-Location
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\backend'; ..\.venv\Scripts\python.exe -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000"
Start-Sleep -Seconds 5
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root'; .\.venv\Scripts\python.exe -m streamlit run frontend\app.py --server.port 8501"
Write-Host "API:      http://127.0.0.1:8000/docs"
Write-Host "Frontend: http://localhost:8501 (opens in your browser)"
