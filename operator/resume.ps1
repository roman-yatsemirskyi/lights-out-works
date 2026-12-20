# RESUME: lift the pause. Seats waiting in `factory.py hold` read the order and carry on by themselves.
# Seats stopped by a hard pause or the kill switch are restarted here; the result is checked, not assumed:
# the log says RESUMED only when every seat reports running=true.
. "$PSScriptRoot\common.ps1"
Add-Order 'resume'
# After the kill switch the run's wake-up routine is paused; resume only the current run's routine.
$cur = Join-Path $Console 'routine\current-run.json'
$woke = ''
if (Test-Path $cur) { $rid = (Get-Content $cur -Raw | ConvertFrom-Json).routine; if (& $Band routine list 2>$null | Where-Object { $_ -match "^$rid\s.*\(paused\)" }) { & $Band routine resume $rid 2>&1 | Out-Null; $woke = $rid } }
$agents = @(Get-FactoryAgents)
$out = @()
$stopped = @(& $Band list 2>$null | Where-Object { $_ -match '/lo-' -and $_ -notmatch 'running=true' } | ForEach-Object { ($_ -split '\s+')[0] })
$agents = @($agents | Where-Object { $_ -in $stopped })
$r = Restart-Seats $agents
$out = $r.out; $down = $r.down
$result = if ($down.Count -eq 0) { "RESUMED: all seats running ($($agents.Count) restarted)" } else { "NOT RESUMED: $($down.Count) seats not running" }
Write-ControlLog 'resume' $result @{ seats = $out; not_running = $down; routine_resumed = $woke }
if ($down.Count -ne 0) { exit 1 }
