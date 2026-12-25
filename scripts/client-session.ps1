# Separate local client probe. Shares the compiler Studio slot and ownership registry.
param(
    [Parameter(Mandatory)][ValidateSet('Start','Status','Stop','Renew','Watch')][string]$Action,
    [ValidatePattern('^[0-9a-f]{32}$')][string]$RunId,
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Run
)
$ErrorActionPreference = 'Stop'
$entry = $PSCommandPath
$repo = Split-Path $PSScriptRoot
$gitDir = git -C $repo rev-parse --path-format=absolute --git-common-dir
if (!$gitDir) { throw 'Cannot locate shared run directory.' }
$root = Join-Path (Split-Path $gitDir) '.local/StudioRuns'
$placeKind = 'ClientProbe'
$Owner = 'compiler-client'
$LeaseMinutes = 20
$Visual = $true
$prepare = {
    if (!$Run) { throw 'Start requires -Run <client probe name>' }
    $place = Join-Path $repo "runs/$Run/ClientProbe.rbxlx"
    $manifest = @{head = git -C $repo rev-parse HEAD; sha256 = (Get-FileHash -LiteralPath $place).Hash}
}
. (Join-Path $PSScriptRoot 'studio-runtime.ps1')
