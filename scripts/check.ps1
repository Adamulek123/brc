param([switch]$All, [string]$Only, [string]$Shard, [switch]$FailFast, [switch]$Quality, [string]$Name, [switch]$NoCache)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    $env:Path = "$HOME/.cargo/bin;$env:Path"
}
$flags = @()
if ($All) { $flags += '--all' }
if ($Only) { $flags += @('--only', $Only) }
if ($Shard) { $flags += @('--shard', $Shard) }
if ($FailFast) { $flags += '--fail-fast' }
if ($NoCache) { $flags += '--no-cache' }
if ($Name) { $flags += @('--name',$Name) }
if (-not $Quality) { $flags += @('--against','baselines/preview.json') }
cargo run --quiet --locked --release -- @flags
exit $LASTEXITCODE
