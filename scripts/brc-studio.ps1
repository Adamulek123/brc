# Windows PowerShell 5.1 or PowerShell 7. Use only with trusted local BRC builds.
# .\brc-studio.ps1 .\Scene.rbxmx -Open
[CmdletBinding()]
param(
    [Parameter(Position=0)][string]$Scene,
    [Parameter(Position=1)][string]$OutputPath,
    [string]$Brc,
    [switch]$Open,
    [switch]$FreezeStatic
)
$ErrorActionPreference = 'Stop'
if (!$Scene) { throw 'Usage: brc-studio.ps1 Scene.rbxmx [Preview.rbxlx] [-Open] [-FreezeStatic] [-Brc path\brc.exe]' }
$source = Get-Item -LiteralPath $Scene
if ($source.PSIsContainer -or $source.Extension -ne '.rbxmx') {
    throw 'Pass the Scene.rbxmx module from a successful BRC build.'
}
$destination = if ($OutputPath) {
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
} else {
    [IO.Path]::ChangeExtension($source.FullName, '.rbxlx')
}
if ([IO.Path]::GetExtension($destination) -ne '.rbxlx') { throw 'Choose an .rbxlx output file.' }
if (Test-Path -LiteralPath $destination) { throw "Already exists: $destination. Choose a new -OutputPath." }

if (!$Brc) {
    $Brc = Join-Path $PSScriptRoot 'brc.exe'
    if (!(Test-Path -LiteralPath $Brc -PathType Leaf)) {
        $Brc = (Get-Command brc.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    }
    if (!$Brc) {
        # Resolve the official launcher without passing asset paths through cmd.exe.
        $homeDir = if ($env:BRC_HOME) { $env:BRC_HOME } else { Join-Path $HOME '.brc' }
        $launcher = Join-Path $homeDir 'bin\brc.cmd'
        if (Test-Path -LiteralPath $launcher -PathType Leaf) {
            $lines = @(Get-Content -LiteralPath $launcher -TotalCount 4)
            if ($lines.Count -in 2,3 -and $lines[0] -ceq '@rem BRC managed launcher' -and
                $lines[-1] -cmatch '^@"%~dp0\.\.\\kits\\([0-9a-f]{64})\\brc\.exe" %\*$') {
                $Brc = Join-Path $homeDir "kits\$($Matches[1])\brc.exe"
            }
        }
    }
}
if (!$Brc) { throw 'Cannot find BRC. Install the Windows kit or pass -Brc path\brc.exe.' }
$exe = (Get-Item -LiteralPath $Brc).FullName
if ([IO.Path]::GetExtension($exe) -ne '.exe') { throw 'Pass the native brc.exe with -Brc.' }

$options = @('preview', $source.FullName, '--output', $destination, '--json')
if ($FreezeStatic) { $options += '--freeze-static' }
$json = & $exe @options
$code = $LASTEXITCODE
$check = $json | ConvertFrom-Json
if ($code -ne 0 -or $check.exit -ne 0 -or !$check.result.gate_passed) {
    throw "Preview failed (exit $code). $($check.error)"
}

Write-Output $destination
Write-Host 'Open this disposable local place in Studio and press Play (F5). The preview appears on the client. Do not publish.'
if ($Open) {
    try { Invoke-Item -LiteralPath $destination }
    catch { throw "Preview created. Open $destination in Roblox Studio manually. $($_.Exception.Message)" }
}
