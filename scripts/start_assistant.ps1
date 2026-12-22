# One command: checks Ollama + model, builds the React UI if needed, starts API + UI on http://127.0.0.1:8000
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "Run scripts\setup.ps1 first."; exit 1 }

# Groq (fast, cloud) is used when GROQ_API_KEY is in .env, unless LLM_PROVIDER=ollama. Only check Ollama if needed.
$envText = if (Test-Path .env) { Get-Content .env -Raw } else { "" }
$useGroq = ($envText -match "(?m)^GROQ_API_KEY=\S+") -and -not ($envText -match "(?m)^LLM_PROVIDER=ollama")
if (-not $useGroq) {
  $model = if ($env:OLLAMA_MODEL) { $env:OLLAMA_MODEL } else { "qwen2.5:7b" }
  if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { Write-Host "Install Ollama from https://ollama.com first."; exit 1 }
  try { Invoke-RestMethod http://127.0.0.1:11434/api/tags | Out-Null } catch { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden; Start-Sleep 3 }
  if (-not ((ollama list) -match [regex]::Escape($model))) { Write-Host "Pulling $model ..."; ollama pull $model }
}

if (-not (Test-Path "frontend-react\dist")) {
  Push-Location frontend-react; npm install --no-audit --no-fund; npm run build; Pop-Location
}
Write-Host "AgentHive Assistant -> http://127.0.0.1:8000 (opens in your browser when ready)"
Start-Job { for ($i = 0; $i -lt 60; $i++) { try { Invoke-RestMethod http://127.0.0.1:8000/api/assistant/health -TimeoutSec 2 | Out-Null; Start-Process "http://127.0.0.1:8000"; break } catch { Start-Sleep 2 } } } | Out-Null
Set-Location "$root\backend"
& $py -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
