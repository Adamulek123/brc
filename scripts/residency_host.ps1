# Windows Edit telemetry for the one registered, disposable Studio process.
param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{32}$')][string]$RunId
)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
public static class ResidencyCpu {
    [DllImport("kernel32.dll")]
    public static extern bool GetSystemTimes(out long idle, out long kernel, out long user);
}
'@
[long]$idle = [long]$kernel = [long]$user = 0
$state = & "$PSScriptRoot/studio-session.ps1" Status -RunId $RunId
if ($state.Owner -ne 'compiler' -or $state.ProcessIds.Count -ne 1 -or
    $state.ExpiresUtc -le [datetime]::UtcNow -or $state.Place -ne "Benchmark-$RunId.rbxlx") {
    throw 'Expected a single managed Edit process'
}
$dir = Split-Path $state.Source
$studio = Get-Process -Id $state.ProcessIds[0]
if ($studio.ProcessName -ne 'RobloxStudioBeta') { throw 'Expected Studio' }
$file = Join-Path $dir "host-$RunId.csv"
$output = [IO.StreamWriter]::new([IO.File]::Open($file, 'CreateNew', 'Write', 'Read'))
try {
    $output.AutoFlush = $true
    $output.WriteLine('utcMs,pid,privateBytes,workingSetBytes,cpuTicks,busy,idleTicks,totalTicks')
    while (!$studio.HasExited) {
        if ([datetime]::UtcNow -ge $state.ExpiresUtc) {
            # A long batch renews at block boundaries. Confirm the same lease and PID.
            $state = & "$PSScriptRoot/studio-session.ps1" Status -RunId $RunId
            if ($state.Owner -ne 'compiler' -or $state.ProcessIds.Count -ne 1 -or
                $state.ProcessIds[0] -ne $studio.Id -or $state.ExpiresUtc -le [datetime]::UtcNow) {
                throw 'Studio lease ended or changed'
            }
        }
        $studio.Refresh()
        $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        $busy = @(Get-Process rustc,link,blender -ErrorAction SilentlyContinue)
        if (![ResidencyCpu]::GetSystemTimes([ref]$idle, [ref]$kernel, [ref]$user)) {
            throw 'Cannot sample host CPU'
        }
        $output.WriteLine((@($now, $studio.Id, $studio.PrivateMemorySize64,
            $studio.WorkingSet64, $studio.TotalProcessorTime.Ticks, $busy.Count,
            $idle, ($kernel + $user)) -join ','))
        Start-Sleep -Milliseconds 100
    }
} finally {
    $output.Dispose()
    $studio.Dispose()
}
