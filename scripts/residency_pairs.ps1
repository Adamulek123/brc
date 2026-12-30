# Run once before each managed launch, then record cleanup after the exact Stop.
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Run,
    [Parameter(Mandatory)][ValidateRange(0,7)][int]$Index,
    [ValidatePattern('^[a-f0-9]{32}$')][string]$Closed
)
$ErrorActionPreference = 'Stop'
$root = Join-Path (Split-Path $PSScriptRoot) "runs/$Run"
$trial = Join-Path $root "trial$Index"
if (& "$PSScriptRoot/studio-session.ps1" Status) { throw 'Studio slot occupied' }
if (Get-Process RobloxStudioBeta -ErrorAction SilentlyContinue) { throw 'Studio is running' }

if ($Closed) {
    $s = Get-Content -Raw -LiteralPath "$trial/session.json" | ConvertFrom-Json
    if ($s.RunId -ne $Closed -or $s.ProcessIds.Count -ne 1 -or $s.Owner -ne 'compiler' -or
        $s.Place -ne "Benchmark-$Closed.rbxlx" -or $s.Source -ne (Resolve-Path "$root/Benchmark.rbxlx").Path) {
        throw 'Session identity changed'
    }
    if (Get-Process -Id $s.ProcessIds[0] -ErrorAction SilentlyContinue) { throw 'PID still present' }
    [pscustomobject]@{
        session = $Closed
        processId = $s.ProcessIds[0]
        closedMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
        registryEmpty = $true
        processExited = $true
    } | ConvertTo-Json | Out-File "$trial/closed.json" -NoClobber
    return
}

if ((Test-Path $trial) -or ($Index -gt 0 -and !(Test-Path "$root/trial$($Index-1)/closed.json"))) {
    throw 'Expected a fresh trial after successful cleanup'
}
$stamp = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
$samples = @(for ($i=0; $i -lt 6; $i++) {
    $procs = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process
    $total = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'"
    [pscustomobject]@{
        utc = [datetime]::UtcNow
        cpu = $total.PercentProcessorTime
        playerCores = ($procs | Where-Object Name -Like 'RobloxPlayerBeta*' | Measure-Object PercentProcessorTime -Sum).Sum / 100
        vmCores = ($procs | Where-Object Name -Like 'vmmem*' | Measure-Object PercentProcessorTime -Sum).Sum / 100
        active = @($procs | Where-Object Name -Match '^(cargo|rustc|link|blender|brc|RobloxStudioBeta)(#\d+)?$').Count
    }
    Start-Sleep -Milliseconds 1000
})
$guard = "$root/guard$($Index)_$stamp.json"
$samples | ConvertTo-Json | Out-File $guard -NoClobber
if (($samples | Measure-Object cpu -Average).Average -gt 17 -or
    @($samples | Where-Object { $_.cpu -gt 35 -or $_.playerCores -gt .3 -or $_.vmCores -gt .25 -or $_.active }).Count) {
    throw 'Host preflight failed'
}
if ((Get-Process rustc,link,cargo,blender,brc -ErrorAction SilentlyContinue) -or
    (Get-CimInstance Win32_PerfFormattedData_PerfProc_Process |
        Where-Object { $_.Name -like 'vmmem*' -and $_.PercentProcessorTime -gt 15 })) {
    throw 'Workload remains'
}
[pscustomobject]@{
    guard = (Get-FileHash $guard).Hash
    passedMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
} | ConvertTo-Json | Out-File "$guard.pass" -NoClobber
