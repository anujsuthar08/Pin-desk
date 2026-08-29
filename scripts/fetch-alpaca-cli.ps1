# Downloads Alpaca's official CLI into tools/ and verifies its checksum.
#
# The binary is not committed (9.5MB and platform-specific), so a fresh clone
# runs this once. The desk falls back to REST if the CLI is absent, but the
# event requires the CLI or MCP server rather than REST alone — so this is not
# optional for a submission run.

$ErrorActionPreference = "Stop"

$version = "0.0.13"
$repoRoot = Split-Path -Parent $PSScriptRoot
$toolsDir = Join-Path $repoRoot "tools"
$base = "https://github.com/alpacahq/cli/releases/download/v$version"

New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null

# Match the running architecture rather than assuming amd64.
$arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
$assetName = "cli_${version}_windows_${arch}.zip"
$zipPath = Join-Path $toolsDir $assetName
$checksumPath = Join-Path $toolsDir "checksums.txt"

Write-Host "Downloading $assetName ..."
Invoke-WebRequest -Uri "$base/$assetName" -OutFile $zipPath
Invoke-WebRequest -Uri "$base/checksums.txt" -OutFile $checksumPath

# Verify before extracting: an unverified binary is not one to run.
$expectedLine = Get-Content $checksumPath | Where-Object { $_ -match [regex]::Escape($assetName) }
if (-not $expectedLine) {
    throw "No checksum published for $assetName"
}
$expected = ($expectedLine -split '\s+')[0]
$actual = (Get-FileHash -Path $zipPath -Algorithm SHA256).Hash.ToLower()

if ($actual -ne $expected.ToLower()) {
    Remove-Item $zipPath -Force
    throw "Checksum mismatch. Expected $expected, got $actual. Download discarded."
}
Write-Host "Checksum verified."

Expand-Archive -Path $zipPath -DestinationPath $toolsDir -Force
$exe = Join-Path $toolsDir "alpaca.exe"
if (-not (Test-Path $exe)) {
    throw "alpaca.exe not found after extraction"
}

Write-Host "Installed to $exe"
& $exe version
