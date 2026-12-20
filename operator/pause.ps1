# PAUSE (soft, default): the operator's order holds every gate; each seat finishes the step in hand,
# then waits inside its turn (`factory.py hold`) until resume or stop. No message reaches any seat.
#   pause.ps1          soft pause, nothing is lost
#   pause.ps1 -Hard    also stops the seats' runtimes at once (the step in hand is lost; prefer the kill switch for emergencies)
param([switch]$Hard)
. "$PSScriptRoot\common.ps1"
Add-Order 'pause'
if (-not $Hard) { Write-ControlLog 'pause' 'soft pause ordered: gates hold, seats wait on the orders file'; exit 0 }
$agents = @(Get-FactoryAgents)
foreach ($a in $agents) { & $Band stop --as $a 2>&1 | Out-Null }
Start-Sleep -Seconds 5
$left = @(Get-FactoryProcesses)
Write-ControlLog 'pause-hard' "stopped $($agents.Count) seats; factory processes left: $($left.Count)" @{ seats = $agents; left = @($left | ForEach-Object { "$($_.ProcessId) $($_.Name)" }) }
