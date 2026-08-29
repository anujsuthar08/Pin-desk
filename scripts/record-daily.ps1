# Runs `pindesk record` once and appends a timestamped line to logs/record.log.
# Invoked daily by a Windows Task Scheduler task (see scripts/README.md) so
# that a day's open-interest snapshot is never silently missed — Alpaca does
# not serve historical OI, so a skipped day cannot be recovered later.

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $repoRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "record.log"

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $logFile -Value "---- $stamp ----"

Set-Location $repoRoot
# Hardcoded, not $env:USERPROFILE — this task runs as SYSTEM, whose profile
# is not the interactive user's, so the env var would resolve to nothing.
$uvExe = "C:\Users\anujs\.local\bin\uv.exe"
try {
    $output = & $uvExe run pindesk record 2>&1 | Out-String
    Add-Content -Path $logFile -Value $output
    if ($LASTEXITCODE -ne 0) {
        Add-Content -Path $logFile -Value "EXIT CODE: $LASTEXITCODE (partial or total failure)"
    }
}
catch {
    Add-Content -Path $logFile -Value "SCRIPT ERROR: $_"
    exit 1
}
