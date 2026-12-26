param([switch]$All, [string]$Only, [string]$Shard, [switch]$FailFast, [switch]$Quality, [string]$Name, [switch]$NoCache, [ValidateRange(1,12)][int]$Jobs, [switch]$ScoresOnly, [string[]]$Focus, [switch]$Shared)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    $env:Path = "$HOME/.cargo/bin;$env:Path"
}
$driver = 'cargo'
$prefix = @()
function Get-BrcCacheDirectory {
    # A missing optional key returns 1. Keep native error handling intact for Cargo.
    $PSNativeCommandUseErrorActionPreference = $false
    git config --local --get brc.sccache 2>$null
}
if ((Get-Command node -CommandType Application -ErrorAction SilentlyContinue) -and
    (Get-Command git -CommandType Application -ErrorAction SilentlyContinue) -and
    (Get-BrcCacheDirectory)) {
    $driver = 'node'
    $prefix = @("$PSScriptRoot/agent-cargo.mjs")
}
$flags = @()
if ($All) { $flags += '--all' }
if ($Only) { $flags += @('--only', $Only) }
if ($PSBoundParameters.ContainsKey('Focus')) {
    if (!$Focus) { throw 'Focus requires one or more exact targets' }
    foreach ($target in $Focus) { $flags += @('--focus', $target) }
}
if ($Shard) { $flags += @('--shard', $Shard) }
if ($FailFast) { $flags += '--fail-fast' }
if ($NoCache) { $flags += '--no-cache' }
if ($ScoresOnly) { $flags += '--scores-only' }
if ($PSBoundParameters.ContainsKey('Jobs')) { $flags += @('--jobs', "$Jobs") }
elseif ($Shared -and !$Focus) { $flags += @('--jobs', '2') }
if ($Name) { $flags += @('--name',$Name) }
if (-not $Quality) { $flags += @('--against','baselines/preview.json') }
if (!$Shared) {
    & $driver @prefix run --quiet --locked --release -- @flags
    exit $LASTEXITCODE
}

# One cooperating check per login session, including separate worktrees.
# Keep the lock through preview generation and release it even on a failed gate.
$queue = [System.Threading.Mutex]::new($false, 'BRC-shared-release-check')
$acquired = $false
try {
    try {
        $acquired = $queue.WaitOne(0)
        if (!$acquired) {
            [Console]::Error.WriteLine('Waiting for another shared BRC check to finish')
            # Return to PowerShell regularly so a queued request can be cancelled.
            while (!$acquired) { $acquired = $queue.WaitOne(500) }
        }
    } catch [System.Threading.AbandonedMutexException] {
        # The previous host exited while holding the mutex. We now own it.
        $acquired = $true
    }
    & $driver @prefix run --quiet --locked --release --jobs 2 -- @flags
    $code = $LASTEXITCODE
} finally {
    if ($acquired) { $queue.ReleaseMutex() }
    $queue.Dispose()
}
exit $code
