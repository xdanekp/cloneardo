# Run the local suites without activating the virtual environment or changing PATH.
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Create .venv and install requirements.txt first (see README.md).'
}
$nodeCommand = Get-Command node.exe -ErrorAction SilentlyContinue
if ($nodeCommand) {
    $nodePath = $nodeCommand.Source
} else {
    $nodeLocation = Join-Path $projectRoot '.test-deps\node-path.txt'
    if (-not (Test-Path -LiteralPath $nodeLocation)) {
        throw 'Install Node.js 24 or restore the project-local runtime (see README.md).'
    }
    $nodePath = Join-Path (Get-Content -LiteralPath $nodeLocation -Raw).Trim() 'node.exe'
    if (-not (Test-Path -LiteralPath $nodePath)) {
        throw 'The project-local Node runtime has moved. Update .test-deps/node-path.txt.'
    }
}
Push-Location $projectRoot
try {
    & $pythonPath -m unittest discover -s tests -p 'test_*.py'
    if ($LASTEXITCODE -ne 0) { throw 'Python tests failed.' }
    & $nodePath --test tests/test_results.cjs tests/test_worker.mjs tests/test_issue_reports.mjs
    if ($LASTEXITCODE -ne 0) { throw 'JavaScript tests failed.' }
} finally {
    Pop-Location
}
