# REVOKE ACCESS: the factory may only read. Seats lose Edit, Write and Bash; code they run
# can no longer write anywhere (.factory\READONLY flag read by the guard). Undo with restore.ps1.
. "$PSScriptRoot\common.ps1"
$seat = Join-Path $Factory '.factory\seat-permissions.json'
$proj = Join-Path $Factory '.claude\settings.json'
Copy-Item $seat (Join-Path $Console 'backup\seat-permissions.json') -Force
Copy-Item $proj (Join-Path $Console 'backup\settings.json') -Force
$ro = '{ "permissions": { "defaultMode": "dontAsk", "allow": ["Read(//d/work/df-run/**)"], "deny": ["Edit", "Write", "Bash", "PowerShell", "WebFetch", "WebSearch", "NotebookEdit"] } }'
Set-Content -Path $seat -Value $ro -Encoding utf8
$p = Get-Content $proj -Raw | ConvertFrom-Json
$p.permissions.allow = @('Read(//d/work/df-run/**)')
$p.permissions.deny = @($p.permissions.deny) + @('Edit', 'Write', 'Bash', 'NotebookEdit')
($p | ConvertTo-Json -Depth 10) | Set-Content -Path $proj -Encoding utf8
Set-Content -Path (Join-Path $Factory '.factory\READONLY') -Value 'revoked by the operator' -Encoding utf8
$agents = @(Get-FactoryAgents)
$r = Restart-Seats $agents
$ok = $r.down.Count -eq 0
Write-ControlLog 'revoke' ($(if ($ok) { "factory is read-only; all $($agents.Count) seats restarted with read-only rights" } else { "REVOKE INCOMPLETE: $($r.down.Count) seats not running" })) @{ seats = $r.out; not_running = $r.down }
