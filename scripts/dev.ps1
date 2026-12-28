<#
Developer tasks for Windows PowerShell. Every task is non-destructive: none
resets a database, deletes data or calls a paid provider.

  .\scripts\dev.ps1 doctor        check the environment (read-only)
  .\scripts\dev.ps1 backend       run the API with reload on 127.0.0.1:8000
  .\scripts\dev.ps1 frontend      run the Vite dev server on 127.0.0.1:5173
  .\scripts\dev.ps1 demo          run the frontend in Demo Mode (no backend)
  .\scripts\dev.ps1 migrate       apply Alembic migrations (upgrade only)
  .\scripts\dev.ps1 check         lint, format check, unit tests, contract check
  .\scripts\dev.ps1 test-e2e      Playwright journeys against the Demo build
  .\scripts\dev.ps1 test-connected  Playwright journey against a running backend
  .\scripts\dev.ps1 integration   PostgreSQL integration suite (creates and
                                  drops its own temporary databases)
#>
param(
    [Parameter(Position = 0)][string]$Task = 'help',
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
# Resolve the repository root with an upper-case drive letter: a lower-case
# drive makes Vitest load two copies of its runner.
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($Root -match '^[a-z]:') { $Root = $Root.Substring(0, 1).ToUpper() + $Root.Substring(1) }
Set-Location $Root
$Py = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) {
    Write-Error 'No virtual environment in .venv. Create one: py -3.13 -m venv .venv'
    exit 2
}

function Invoke-Step([scriptblock]$Block) {
    & $Block
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($Task) {
    'doctor' {
        Push-Location backend
        try { & $Py -m judge_api.doctor @Rest; $code = $LASTEXITCODE } finally { Pop-Location }
        exit $code
    }
    'backend' {
        & $Py -m uvicorn judge_api.main:create_app --factory --reload --reload-dir backend --host 127.0.0.1 --port 8000
    }
    'frontend' { npm.cmd --prefix frontend run dev }
    'demo' { npm.cmd --prefix frontend run dev:demo }
    'migrate' {
        Invoke-Step { & $Py -m alembic -c backend/alembic.ini upgrade head }
        Invoke-Step { & $Py -m alembic -c backend/alembic.ini current }
    }
    'check' {
        Push-Location backend
        try {
            Invoke-Step { & $Py -m ruff check . }
            Invoke-Step { & $Py -m ruff format --check . }
            Invoke-Step { & $Py -m judge_api.openapi --output ../frontend/src/api/generated/openapi.json --check }
        } finally { Pop-Location }
        Invoke-Step { & $Py -m pytest backend/tests/unit -q }
        Invoke-Step { npm.cmd --prefix frontend run typecheck }
        Invoke-Step { npm.cmd --prefix frontend run lint }
        Invoke-Step { npm.cmd --prefix frontend run format:check }
        Invoke-Step { npm.cmd --prefix frontend run test }
    }
    'test-e2e' { Invoke-Step { npm.cmd --prefix frontend run test:e2e } }
    'test-connected' { Invoke-Step { npm.cmd --prefix frontend run test:e2e:connected } }
    'integration' { Invoke-Step { & $Py -m pytest backend/tests/integration -q } }
    default { Get-Content $PSCommandPath -TotalCount 14 | Select-Object -Skip 1 }
}
