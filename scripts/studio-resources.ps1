#Requires -Version 7.2
# Read-only, including when there is no BRC checkout, lease or installed Studio.
param([ValidateRange(0,10000)][int]$SampleMs = 1000)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Use PowerShell 7 on Windows.' }
$names = 'StudioMCP','RobloxStudioBeta','RobloxPlayerBeta'

function Get-StudioSample {
    foreach ($process in (Get-Process -Name $names -ErrorAction SilentlyContinue)) {
        try {
            $start = $process.StartTime
            if (!$start) { continue }
            $parent = $process.Parent
            $hostProcess = $parent.Parent
            [pscustomobject]@{
                Id = $process.Id
                Name = $process.ProcessName
                Start = $start.ToUniversalTime().Ticks
                Parent = $parent.ProcessName
                Grandparent = $hostProcess.ProcessName
                Bytes = $process.WorkingSet64
                Cpu = $process.CPU
            }
        } catch {
            # A process can exit between enumeration and sampling.
            Write-Verbose "Could not read PID $($process.Id)."
        } finally {
            $process.Dispose()
        }
    }
}

$previous = @{}
$timer = [Diagnostics.Stopwatch]::StartNew()
if ($SampleMs) {
    foreach ($row in Get-StudioSample) { $previous[$row.Id] = $row }
    $timer.Restart()
    Start-Sleep -Milliseconds $SampleMs
}
$rows = @(Get-StudioSample)
$timer.Stop()
$groups = foreach ($group in ($rows | Group-Object Name, Parent, Grandparent)) {
    $first = $group.Group[0]
    $deltas = @(foreach ($row in $group.Group) {
        $old = $previous[$row.Id]
        if ($old -and $old.Start -eq $row.Start -and $null -ne $old.Cpu -and $null -ne $row.Cpu) {
            $row.Cpu - $old.Cpu
        }
    })
    [pscustomobject]@{
        Name = $first.Name
        Parent = $first.Parent
        Grandparent = $first.Grandparent
        Count = $group.Count
        WorkingSetMiB = [math]::Round(($group.Group | Measure-Object Bytes -Sum).Sum / 1MB, 2)
        CpuSamples = $deltas.Count
        CpuSeconds = if ($deltas.Count) { [math]::Round(($deltas | Measure-Object -Sum).Sum, 4) }
    }
}
[pscustomobject]@{
    ReadOnly = $true
    SampleMs = if ($SampleMs) { $timer.ElapsedMilliseconds } else { 0 }
    StudioMCP = @($rows | Where-Object Name -eq 'StudioMCP').Count
    Groups = @($groups)
}
