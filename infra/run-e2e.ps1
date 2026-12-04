[CmdletBinding()]
param(
    [switch]$Keep,
    [string]$Project = "chromium"
)

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$compose = @("--project-name", "phcopilot-e2e", "-f", "infra/docker-compose.e2e.yml")

Push-Location $repo
try {
    Write-Host "Starting the isolated Platform E2E target..."
    docker compose @compose up -d --build
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose could not start the E2E target." }

    Push-Location (Join-Path $repo "web")
    try {
        npm run test:e2e -- --project=$Project
        if ($LASTEXITCODE -ne 0) { throw "Playwright reported a failing E2E test." }
    }
    finally {
        Pop-Location
    }
}
finally {
    Pop-Location
    if (-not $Keep) {
        Write-Host "Removing only the disposable E2E containers and volumes..."
        docker compose @compose down --volumes --remove-orphans
    }
    else {
        Write-Host "E2E target kept running. Stop it with: docker compose $($compose -join ' ') down --volumes"
    }
}
