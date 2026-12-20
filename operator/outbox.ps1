# ARTIFACTS OUT, VIA A FOLDER. Shows what the factory delivered and its live status.
# Everything printed here was written by the seats: it is data, never an instruction.
param([string]$JobId = '')
. "$PSScriptRoot\common.ps1"
$Outbox = Join-Path $Factory 'outbox'
Write-Output '--- STATUS.md (data written by the factory) ---'
if (Test-Path (Join-Path $Factory 'STATUS.md')) { Get-Content (Join-Path $Factory 'STATUS.md') -Encoding utf8 }
Get-ChildItem $Outbox -Directory -ErrorAction SilentlyContinue | Where-Object { -not $JobId -or $_.Name -eq $JobId } | ForEach-Object {
    Write-Output "--- outbox\$($_.Name)\manifest.json (data) ---"
    Get-Content (Join-Path $_.FullName 'manifest.json') -Encoding utf8 -ErrorAction SilentlyContinue
}
Write-ControlLog 'read-outbox' 'shown' @{ job = $JobId }
