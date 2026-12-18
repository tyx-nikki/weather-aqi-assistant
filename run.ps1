param([switch]$Standalone)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$coursePython = Join-Path $PSScriptRoot '..\lab5\.venv\Scripts\python.exe'
if (-not $Standalone -and (Test-Path -LiteralPath $coursePython) -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot '..\lab5\.model_cache'))) {
    $taskPython = $coursePython
    if (-not $env:WEATHER_SEMANTIC) { $env:WEATHER_SEMANTIC = '1' }
    $env:HF_HUB_OFFLINE = '1'
}
if (-not (Test-Path -LiteralPath $taskPython)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Please install Python 3.11 or newer, then retry.' }
    & $taskPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
& $taskPython -c "import bs4, flask"
if ($LASTEXITCODE -ne 0) {
    if ($taskPython -eq $coursePython) { throw 'Course environment lacks Flask or bs4. Use the standalone venv.' }
    & $taskPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
Write-Host 'Open http://127.0.0.1:5000 in your browser.'
Write-Host 'Saved snapshots work without a model key. Set MODEL_* environment variables to enable AI.'
& $taskPython app.py
