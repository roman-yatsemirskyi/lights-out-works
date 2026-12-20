# KILL SWITCH. Stops every seat, every test or build the seats started, then proves nothing is left.
#   powershell -ExecutionPolicy Bypass -File D:\work\df-run-control\stop.ps1 [-Hard]
# -Hard also stops the Band daemon itself.
param([switch]$Hard)
. "$PSScriptRoot\common.ps1"
Add-Order 'stop'
# No wake-up signal may restart the factory after the switch: pause every active wake-up routine first.
$paused = @()
foreach ($l in @(& $Band routine list 2>$null)) { if ($l -match '^(\S+)\s+Lights-Out Works wake-up: .*\(active\)') { & $Band routine pause $Matches[1] 2>&1 | Out-Null; $paused += $Matches[1] } }
$stillActive = @(& $Band routine list 2>$null | Where-Object { $_ -match 'Lights-Out Works wake-up: .*\(active\)' })
$before = @(Get-FactoryProcesses)
& $Band stop --all 2>&1 | Out-Null
Start-Sleep -Seconds 3
foreach ($p in @(Get-FactoryProcesses)) { try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop } catch { } }
if ($Hard) { & $Band daemon stop 2>&1 | Out-Null }
Start-Sleep -Seconds 2
$left = @(Get-FactoryProcesses)
$detail = @{ routines_paused = $paused; routines_still_active = $stillActive.Count; before = @($before | ForEach-Object { "$($_.ProcessId) $($_.Name)" }); left = @($left | ForEach-Object { "$($_.ProcessId) $($_.Name)" }); hard = [bool]$Hard }
if ($left.Count -eq 0 -and $stillActive.Count -eq 0) { Write-ControlLog 'stop' "CLEAN: $($before.Count) factory processes stopped, 0 left; $($paused.Count) wake-up routines paused, 0 active" $detail; exit 0 }
Write-ControlLog 'stop' "NOT CLEAN: $($left.Count) processes still running, $($stillActive.Count) wake-up routines active" $detail; exit 1
