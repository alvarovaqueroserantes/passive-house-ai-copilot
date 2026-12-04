<#
Run the canonical licensed-workbook gate from a Windows Git checkout/worktree.

Docker cannot follow the Windows absolute path stored in a worktree's `.git` file.
Mount the worktree-specific and shared Git directories separately, then point Git's
environment at those Linux paths so index-mode guards inspect the actual checkout.
#>
[CmdletBinding()]
param(
    # Pass pytest selectors/options to run a focused check against the same
    # licensed-workbook image and Git metadata as the canonical gate.
    [Parameter(Position = 0)]
    [string[]]$PytestArgs,
    # Refresh the gate image before a focused run, when dependencies changed.
    [switch]$Build
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$previousGitDir = $env:PLATFORM_GATE_GIT_DIR
$previousCommonDir = $env:PLATFORM_GATE_GIT_COMMON_DIR

function Convert-ToDockerSource([string]$PathValue) {
    if (-not (Test-Path -LiteralPath $PathValue -PathType Container)) {
        throw "Git metadata directory does not exist: $PathValue"
    }
    return (Resolve-Path -LiteralPath $PathValue).Path.Replace("\", "/")
}

Push-Location $repoRoot
try {
    $worktreeGitDir = (& git rev-parse --absolute-git-dir).Trim()
    if ($LASTEXITCODE -ne 0) { throw "git rev-parse --absolute-git-dir failed" }
    $commonGitDir = (& git rev-parse --path-format=absolute --git-common-dir).Trim()
    if ($LASTEXITCODE -ne 0) { throw "git rev-parse --git-common-dir failed" }

    $env:PLATFORM_GATE_GIT_DIR = Convert-ToDockerSource $worktreeGitDir
    $env:PLATFORM_GATE_GIT_COMMON_DIR = Convert-ToDockerSource $commonGitDir
    $composeArgs = @(
        "-f", "infra/gate.compose.yml",
        "-f", "infra/gate.worktree.compose.yml",
        "run", "--rm"
    )
    if ((-not $PytestArgs -or $PytestArgs.Count -eq 0) -or $Build) {
        # The full gate refreshes its image; focused runs reuse it unless asked.
        $composeArgs += "--build"
    }
    $composeArgs += "gate"
    if ($PytestArgs -and $PytestArgs.Count -gt 0) {
        $reportDirectory = Join-Path $repoRoot "ai-svc/phpp-graph/build/gate-reports"
        New-Item -ItemType Directory -Path $reportDirectory -Force | Out-Null
        Remove-Item -LiteralPath (Join-Path $reportDirectory "focused.xml") -Force -ErrorAction SilentlyContinue
        $composeArgs += @(
            "python", "-m", "pytest", "-x", "-m", "not agent_eval and not jev_live",
            "-p", "no:cacheprovider",
            "-o", "junit_logging=all",
            "--junitxml=/repo/ai-svc/phpp-graph/build/gate-reports/focused.xml"
        ) + $PytestArgs
    }

    & docker compose @composeArgs
    $gateExitCode = $LASTEXITCODE
}
finally {
    if ($null -eq $previousGitDir) {
        Remove-Item Env:PLATFORM_GATE_GIT_DIR -ErrorAction SilentlyContinue
    } else {
        $env:PLATFORM_GATE_GIT_DIR = $previousGitDir
    }
    if ($null -eq $previousCommonDir) {
        Remove-Item Env:PLATFORM_GATE_GIT_COMMON_DIR -ErrorAction SilentlyContinue
    } else {
        $env:PLATFORM_GATE_GIT_COMMON_DIR = $previousCommonDir
    }
    Pop-Location
}

exit $gateExitCode
