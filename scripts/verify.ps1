param([switch]$OfflineTests)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the project virtual environment using the README instructions.'
}

function Invoke-ProjectPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Verification failed: $($args -join ' ')" }
}

$autoload = $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
Push-Location -LiteralPath $root
try {
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
    Invoke-ProjectPython -m pip check
    if ($OfflineTests) {
        Write-Output 'SQLite in-memory checks. PostgreSQL readiness, applied migrations and concurrency require the full verification.'
        Invoke-ProjectPython manage.py check --settings=config.test_sqlite
        Invoke-ProjectPython manage.py makemigrations --check --dry-run --settings=config.test_sqlite
        Invoke-ProjectPython -m pytest --ds=config.test_sqlite -p pytest_django.plugin -p pytest_cov.plugin --cov=operations --cov-fail-under=80 --deselect=tests/test_ingestion.py::test_concurrent_batches_with_overlapping_ids --deselect=tests/test_work_queue.py::test_concurrent_publish_and_claim
        return
    }
    Invoke-ProjectPython manage.py check_local_database
    Invoke-ProjectPython manage.py check
    Invoke-ProjectPython manage.py makemigrations --check --dry-run
    Invoke-ProjectPython manage.py migrate --check
    Invoke-ProjectPython -m pytest -p pytest_django.plugin -p pytest_cov.plugin --cov=operations --cov-fail-under=80
} finally {
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = $autoload
    Pop-Location
}
