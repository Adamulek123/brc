param([switch]$All, [string]$Only, [string]$Shard, [switch]$FailFast, [switch]$Quality, [string]$Name, [switch]$NoCache, [ValidateRange(1,12)][int]$Jobs, [switch]$ScoresOnly, [string[]]$Focus)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    $env:Path = "$HOME/.cargo/bin;$env:Path"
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
if ($Name) { $flags += @('--name',$Name) }
if (-not $Quality) { $flags += @('--against','baselines/preview.json') }
cargo run --quiet --locked --release -- @flags
exit $LASTEXITCODE
