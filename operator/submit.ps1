# TASKS IN, VIA A FOLDER. The operator never chats with the seats.
#   submit.ps1 D:\path\to\my-job.md [-JobId my-job] [-NoStart]
# Copies the job file into the factory inbox (the seats can read it, never write it)
# and sets up the run's Band wake-up routine (wake_routine.py): fixed text, no job content, every 30 min.
# The coordinator takes the job from the inbox itself.
param([Parameter(Mandatory = $true)][string]$JobFile, [string]$JobId = '', [switch]$NoStart, [switch]$KeepOrders, [switch]$OnDemand)
. "$PSScriptRoot\common.ps1"
# A new job starts with no standing orders, so the run's intervention count is honest.
if (-not $KeepOrders -and (Test-Path $Orders) -and ((Get-Content $Orders -Raw) -replace '[\s\ufeff]', '')) { Write-ControlLog 'submit' 'REFUSED: standing orders present; run clear-orders.ps1 first (or -KeepOrders)'; exit 2 }
if (-not (Test-Path -LiteralPath $JobFile)) { Write-ControlLog 'submit' "REFUSED: no such file"; exit 2 }
if (-not $JobId) { $JobId = [IO.Path]::GetFileNameWithoutExtension($JobFile) }
$JobId = ($JobId.ToLower() -replace '[^a-z0-9-]+', '-').Trim('-')
if ($JobId -notmatch '^[a-z0-9][a-z0-9-]{0,62}$') { Write-ControlLog 'submit' "REFUSED: bad job id '$JobId'"; exit 2 }
if (Test-Path (Join-Path $Factory "jobs\$JobId\job.md")) { Write-ControlLog 'submit' "REFUSED: job $JobId already exists"; exit 2 }
$Inbox = Join-Path $Factory 'inbox'
New-Item -ItemType Directory -Force $Inbox | Out-Null
$dest = Join-Path $Inbox "$JobId.md"
Copy-Item -LiteralPath $JobFile -Destination $dest -Force
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $dest).Hash.ToLower()
Write-ControlLog 'submit' "job file placed: inbox\$JobId.md" @{ job = $JobId; sha256 = $hash }
if ($NoStart) { exit 0 }
# Seats stopped by an earlier stop.ps1 never open a session in the new room: bring every stopped seat's worker up first.
foreach ($line in @(& $Band list 2>$null)) {
    if ($line -match '^(\S+/lo-[\w-]+)\s.*running=false') {
        $a = $Matches[1]
        $s = @(& $Band sessions --as $a 2>$null | ForEach-Object { if ($_ -match '^(\S+)\s+room=') { $Matches[1] } }) | Select-Object -Last 1
        if ($s) { & $Band restart --as $a --host-session $s 2>&1 | Out-Null } else { & $Band restart --as $a 2>&1 | Out-Null }
        Write-ControlLog 'seat-up' "$a worker started before the run"
    }
}
$wargs = @((Join-Path $Console 'wake_routine.py'), 'start', $JobId); if ($OnDemand) { $wargs += '--on-demand' }
$out = (& python @wargs 2>&1 | Out-String).Trim()
$ok = $LASTEXITCODE -eq 0
Write-Output $out
Write-ControlLog 'start-signal' ($(if ($ok) { $(if ($OnDemand) { 'run routine set up: first wake-up fired, then on demand (console watchdog)' } else { 'run routine set up: first wake-up fired, then every 30 min' }) } else { "FAILED $LASTEXITCODE" })) @{ job = $JobId }
if (-not $ok) { exit 1 }
