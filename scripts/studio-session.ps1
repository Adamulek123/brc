param(
    [Parameter(Mandatory)][ValidateSet('Start', 'Status', 'Stop','Renew','Watch','Reap')][string]$Action,
    [ValidatePattern('^[0-9a-f]{32}$')][string]$RunId,
    [string]$Owner,
    [ValidateRange(1,1440)][int]$LeaseMinutes = 45,
    [switch]$Parallel,
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Run
)

$ErrorActionPreference = 'Stop'

$entry = $PSCommandPath
$repo = Split-Path $PSScriptRoot
$gitDir = git -C $repo rev-parse --path-format=absolute --git-common-dir
if (!$gitDir) { throw 'Cannot locate shared run directory.' }
$root = Join-Path (Split-Path $gitDir) '.local/StudioRuns'
$placePattern = 'Benchmark-{0}.rbxlx'
$Visual = $true
$prepare = {
    if (!$Run) { throw 'Start requires -Run <preview name>' }
    $place = Join-Path $repo "runs/$Run/Benchmark.rbxlx"
    $manifest = @{
        head = git -C $repo rev-parse HEAD
        sha256 = (Get-FileHash -LiteralPath $place).Hash
    }
}
. (Join-Path $PSScriptRoot 'studio-runtime.ps1')
