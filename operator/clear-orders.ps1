# Archive the operator's standing orders and start clean (for example after a kill-switch test).
. "$PSScriptRoot\common.ps1"
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
Copy-Item $Orders (Join-Path $Console "backup\orders-$stamp.md") -Force
Set-Content -Path $Orders -Value '' -Encoding utf8 -NoNewline
Write-ControlLog 'clear-orders' "orders archived to backup\orders-$stamp.md and cleared"
