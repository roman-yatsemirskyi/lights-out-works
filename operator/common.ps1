# Operator console for the Lights-Out Works factory. Lives OUTSIDE D:\work\df-run;
# the factory's seats are denied read and write access to this folder.
$ErrorActionPreference = 'Continue'
$Factory  = 'D:\work\df-run'
$Console  = 'D:\work\df-run-control'
$Orders   = Join-Path $Factory '.factory\orders.md'
$LogFile  = Join-Path $Console 'control-log.jsonl'
$Band     = Join-Path $env:LOCALAPPDATA 'Band\band.exe'
# Only these programs can be factory workers; the Band Desktop window and its web views are never touched.
$WorkerNames = @('claude.exe', 'node.exe', 'cmd.exe', 'python.exe', 'pythonw.exe', 'py.exe', 'bash.exe', 'sh.exe', 'git.exe', 'jam.exe', 'docker.exe')

function Write-ControlLog([string]$Command, [string]$Result, $Detail = $null) {
    $rec = [ordered]@{ at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'); command = $Command; result = $Result; detail = $Detail }
    ($rec | ConvertTo-Json -Compress -Depth 5) | Add-Content -Path $LogFile -Encoding utf8
    Write-Output "[$($rec.at)] $Command -> $Result"
}

function Add-Order([string]$Line) {
    Add-Content -Path $Orders -Value $Line -Encoding utf8
}

function Get-FactoryAgents {
    & $Band list 2>$null | ForEach-Object { if ($_ -match '^(\S+/lo-[\w-]+)\s') { $Matches[1] } }
}

# Every process that belongs to the factory: children of the Band daemon (the
# seats' Claude Code runtimes and whatever they started) plus anything whose
# command line points into the factory folder. The console's own process is skipped.
function Get-FactoryProcesses {
    $all = Get-CimInstance Win32_Process
    $byParent = @{}
    foreach ($p in $all) { if (-not $byParent.ContainsKey([int]$p.ParentProcessId)) { $byParent[[int]$p.ParentProcessId] = @() }; $byParent[[int]$p.ParentProcessId] += $p }
    $found = @{}
    $roots = $all | Where-Object { $_.Name -ieq 'jamd.exe' }
    $queue = New-Object System.Collections.Queue
    foreach ($r in $roots) { foreach ($c in @($byParent[[int]$r.ProcessId])) { if ($c) { $queue.Enqueue($c) } } }
    while ($queue.Count -gt 0) {
        $p = $queue.Dequeue()
        if ($found.ContainsKey([int]$p.ProcessId)) { continue }
        $found[[int]$p.ProcessId] = $p
        foreach ($c in @($byParent[[int]$p.ProcessId])) { if ($c) { $queue.Enqueue($c) } }
    }
    foreach ($p in $all) {
        if ($p.Name -in $WorkerNames -and $p.CommandLine -and $p.CommandLine -like '*D:\work\df-run\*' -and $p.CommandLine -notlike '*df-run-control*') { $found[[int]$p.ProcessId] = $p }
    }
    $found.Remove([int]$PID) | Out-Null
    $found.Values | Where-Object { $_.Name -in $WorkerNames }
}

# Restart seats so they pick up new rights or come back after a stop. An owned seat has one host
# session per room, so each bound session is restarted by name. Returns what happened and which seats
# are still not running; callers log that, never an assumed success.
function Restart-Seats([string[]]$Agents) {
    $out = @()
    foreach ($a in $Agents) {
        $lines = @(& $Band sessions --as $a 2>$null)
        $sessions = @($lines | Where-Object { $_ -match 'binding=bound' } | ForEach-Object { ($_ -split '\s+')[0] })
        if ($sessions.Count -eq 0) { $sessions = @($lines | Where-Object { $_ -match '^\S+\s+room=' -and $_ -notmatch 'room=\(parked\)' } | ForEach-Object { ($_ -split '\s+')[0] }) }
        if ($sessions.Count -eq 0) { $out += "${a}: " + ((& $Band restart --as $a 2>&1) -join ' ') }
        foreach ($s in $sessions) { $out += "${a} ${s}: " + ((& $Band restart --as $a --host-session $s 2>&1) -join ' ') }
    }
    Start-Sleep -Seconds 8
    $down = @(& $Band list 2>$null | Where-Object { $_ -match '/lo-' -and $_ -notmatch 'running=true' })
    @{ out = $out; down = $down }
}
