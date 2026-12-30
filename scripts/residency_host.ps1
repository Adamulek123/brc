# Windows Edit telemetry for the one registered, disposable Studio process.
param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{32}$')][string]$RunId
)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
public static class ResidencyCpu {
    [DllImport("kernel32.dll")]
    public static extern bool GetSystemTimes(out long idle, out long kernel, out long user);

    [StructLayout(LayoutKind.Sequential)]
    public struct Counters {
        public uint Size, PageFaultCount;
        public UIntPtr PeakWorkingSet, WorkingSet, PeakPagedPool, PagedPool,
            PeakNonPagedPool, NonPagedPool, Pagefile, PeakPagefile, PrivateUsage;
    }

    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool K32GetProcessMemoryInfo(IntPtr process, out Counters counters, uint size);

    public static Counters Read(Process process) {
        // Process.PrivateMemorySize64 after Refresh can enumerate the entire host.
        Counters result;
        if (!K32GetProcessMemoryInfo(process.Handle, out result, (uint)Marshal.SizeOf<Counters>()))
            throw new Win32Exception();
        return result;
    }

    public static Task Sample(Process process, string path, CancellationToken stop) {
        return Task.Factory.StartNew(() => {
            using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            using (var writer = new StreamWriter(file) { AutoFlush = true }) {
                writer.WriteLine("utcMs,pid,privateBytes,workingSetBytes,cpuTicks,idleTicks,totalTicks");
                while (!stop.IsCancellationRequested && !process.HasExited) {
                    long now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    var memory = Read(process);
                    if (!GetSystemTimes(out long idle, out long kernel, out long user))
                        throw new Win32Exception();
                    writer.WriteLine("{0},{1},{2},{3},{4},{5},{6}", now, process.Id,
                        memory.PrivateUsage, memory.WorkingSet, process.TotalProcessorTime.Ticks, idle, kernel + user);
                    stop.WaitHandle.WaitOne(100);
                }
            }
        }, TaskCreationOptions.LongRunning);
    }

    // Do not block the Studio counter clock on a system-wide process list.
    public static Task WatchBuilds(string path, CancellationToken stop) {
        return Task.Run(async () => {
            using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            using (var writer = new StreamWriter(file) { AutoFlush = true }) {
                writer.WriteLine("utcMs,endMs,busy");
                while (!stop.IsCancellationRequested) {
                    long start = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                    int busy = 0;
                    foreach (var proc in Process.GetProcesses()) {
                        using (proc) {
                            switch (proc.ProcessName.ToLowerInvariant()) {
                                case "rustc": case "link": case "blender": ++busy; break;
                            }
                        }
                    }
                    writer.WriteLine("{0},{1},{2}", start, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(), busy);
                    await Task.Delay(100);
                }
            }
        });
    }
}
'@
$state = & "$PSScriptRoot/studio-session.ps1" Status -RunId $RunId
if ($state.Owner -ne 'compiler' -or $state.ProcessIds.Count -ne 1 -or
    $state.ExpiresUtc -le [datetime]::UtcNow -or $state.Place -ne "Benchmark-$RunId.rbxlx") {
    throw 'Expected a single managed Edit process'
}
$dir = Split-Path $state.Source
$studio = Get-Process -Id $state.ProcessIds[0]
if ($studio.ProcessName -ne 'RobloxStudioBeta') { throw 'Expected Studio' }
$file = Join-Path $dir "host-$RunId.csv"
$stop = [Threading.CancellationTokenSource]::new()
$guard = $sampler = $null
try {
    $guard = [ResidencyCpu]::WatchBuilds((Join-Path $dir "builds-$RunId.csv"), $stop.Token)
    $sampler = [ResidencyCpu]::Sample($studio, $file, $stop.Token)
    while (!$studio.HasExited) {
        if ([datetime]::UtcNow -ge $state.ExpiresUtc) {
            # A long batch renews at block boundaries. Confirm the same lease and PID.
            $state = & "$PSScriptRoot/studio-session.ps1" Status -RunId $RunId
            if ($state.Owner -ne 'compiler' -or $state.ProcessIds.Count -ne 1 -or
                $state.ProcessIds[0] -ne $studio.Id -or $state.ExpiresUtc -le [datetime]::UtcNow) {
                throw 'Studio lease ended or changed'
            }
        }
        if ($guard.IsCompleted -or $sampler.IsCompleted) { break }
        Start-Sleep -Milliseconds 250
    }
} finally {
    $stop.Cancel()
    try {
        if ($sampler) { $sampler.GetAwaiter().GetResult() | Out-Null }
        if ($guard) { $guard.GetAwaiter().GetResult() | Out-Null }
    } finally {
        $studio.Dispose()
        $stop.Dispose()
    }
}
