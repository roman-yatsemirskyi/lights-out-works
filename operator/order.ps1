# CHANGE ON THE GO. Examples:
#   order.ps1 'require myjob: export results as CSV'
#   order.ps1 'redo myjob stage 2'
# The factory reads orders at every gate and logs each one it obeys as an intervention.
param([Parameter(Mandatory = $true)][string]$Order)
. "$PSScriptRoot\common.ps1"
if ($Order -notmatch '^(pause|resume|stop( [a-z0-9-]+)?|redo [a-z0-9-]+ stage \S+|require [a-z0-9-]+\s*:.+)$') { Write-ControlLog 'order' "REFUSED: unknown order '$Order'"; exit 2 }
Add-Order $Order
Write-ControlLog 'order' "queued: $Order"
