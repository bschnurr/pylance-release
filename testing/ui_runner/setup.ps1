param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$runnerRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$requirements = Join-Path $runnerRoot "requirements.txt"
$environmentRoot = Join-Path $env:USERPROFILE ".pylance-visual-studio-ui-runner\venv"
$environmentPython = Join-Path $environmentRoot "Scripts\python.exe"
$stampPath = Join-Path $environmentRoot ".requirements-sha256"
$requirementsHash = (Get-FileHash $requirements -Algorithm SHA256).Hash

if (-not (Test-Path $environmentPython)) {
    & $Python -m venv $environmentRoot
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create the UI runner virtual environment."
    }
}

$installedHash = if (Test-Path $stampPath) {
    Get-Content $stampPath -Raw
}
else {
    ""
}

if ($installedHash.Trim() -ne $requirementsHash) {
    & $environmentPython -m pip install `
        --disable-pip-version-check `
        --quiet `
        -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install the UI runner dependencies."
    }
    Set-Content -Path $stampPath -Value $requirementsHash -NoNewline
}

Write-Output $environmentPython
