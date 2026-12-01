$ErrorActionPreference = 'Stop'
$taskProjectRoot = Split-Path -Parent $PSScriptRoot
$taskPython = Join-Path $taskProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) { throw 'Please create the project .venv first (see README).' }
$taskDockerCommand = Get-Command docker -ErrorAction SilentlyContinue
$taskDocker = if ($taskDockerCommand) { $taskDockerCommand.Source } else {
    @(
        (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe'),
        (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $taskDocker) { throw 'Docker Desktop was not found.' }
Push-Location $taskProjectRoot
try {
    # Kept as a compatibility entry point; both account types use the same site.
    & $taskPython scripts/configure_steam.py --prepare-only
    if ($LASTEXITCODE -ne 0) { throw 'Steam configuration was not completed.' }
    & $taskDocker compose up --detach --build --wait --wait-timeout 120
    if ($LASTEXITCODE -ne 0) { throw 'Startup failed. Check Docker Desktop and the command output.' }
    Write-Host 'Open http://localhost:8080. Use demo access or your own account; configure Steam Key in the page.'
} finally { Pop-Location }
