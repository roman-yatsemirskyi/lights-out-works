# RESTORE ACCESS after revoke.ps1.
. "$PSScriptRoot\common.ps1"
Copy-Item (Join-Path $Console 'backup\seat-permissions.json') (Join-Path $Factory '.factory\seat-permissions.json') -Force
Copy-Item (Join-Path $Console 'backup\settings.json') (Join-Path $Factory '.claude\settings.json') -Force
Remove-Item (Join-Path $Factory '.factory\READONLY') -Force -ErrorAction SilentlyContinue
$agents = @(Get-FactoryAgents)
$r = Restart-Seats $agents
$ok = $r.down.Count -eq 0
Write-ControlLog 'restore' ($(if ($ok) { "normal rights restored; all $($agents.Count) seats restarted" } else { "RESTORE INCOMPLETE: $($r.down.Count) seats not running" })) @{ seats = $r.out; not_running = $r.down }
