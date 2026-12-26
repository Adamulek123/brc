# Run in Windows PowerShell 5.1 and pwsh with a real, trusted release module.
# .\tests\test-brc-studio.ps1 .\runs\example\Scene.rbxmx -Brc .\target\release\brc.exe
param(
    [Parameter(Mandatory,Position=0)][string]$Scene,
    [string]$Brc = '.\target\release\brc.exe'
)
$ErrorActionPreference = 'Stop'
$tool = Join-Path (Split-Path $PSScriptRoot) 'scripts\brc-studio.ps1'
$exe = (Get-Item -LiteralPath $Brc).FullName
$source = (Get-Item -LiteralPath $Scene).FullName
$check = & $exe verify $source --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Test requires a verified BRC game module.' }

function Expect-Failure([scriptblock]$Action, [string]$Pattern) {
    try { & $Action | Out-Null }
    catch {
        if ($_.Exception.Message -match $Pattern) { return }
        throw
    }
    throw "Expected error matching $Pattern"
}

$root = Join-Path (Get-Location).Path ('brc-studio-test-' + [guid]::NewGuid().ToString('N'))
$previousHome = $env:BRC_HOME
$previousPath = $env:PATH
[void][IO.Directory]::CreateDirectory($root)
try {
    $module = Join-Path $root 'model [1] & demo.rbxmx'
    [IO.File]::Copy($source, $module)
    $place = & $tool $module -Brc $exe
    if ($place -cne [IO.Path]::ChangeExtension($module, '.rbxlx')) { throw 'Wrong default output.' }
    $xml = [IO.File]::ReadAllText($place)
    $original = [IO.File]::ReadAllText($source)
    $item = $original.Substring('<roblox version="4">'.Length)
    $item = $item.Substring(0, $item.Length - '</roblox>'.Length)
    if (!$xml.Contains($item)) { throw 'Module source or packet changed.' }
    $doc = [xml]$xml
    $path = '/roblox/Item[@class="ReplicatedStorage"]/Item[@class="ModuleScript"]'
    if ($doc.SelectNodes($path).Count -ne 1) { throw 'Missing or duplicate CompiledScene.' }
    if ($doc.SelectNodes('//Item[@class="Script" or @class="LocalScript"]').Count -ne 1) {
        throw 'Expected exactly one running script.'
    }
    $client = $doc.SelectSingleNode('/roblox/Item[@class="ReplicatedFirst"]/Item[@class="LocalScript"]/Properties/ProtectedString').InnerText
    if (!$client.Contains("local frames = $($check.result.frames)") -or !$client.Contains('local freezeStatic = false') -or
        !$client.Contains('create("new"') -or !$client.Contains('if frames > 1 then handle("play", 1) end')) {
        throw 'Unexpected client configuration.'
    }
    $hash = (Get-FileHash -LiteralPath $place).Hash
    Expect-Failure { & $tool $module -Brc $exe } 'Already exists'
    Expect-Failure { & $tool $module $source -Brc $exe } 'rbxlx'
    Expect-Failure { & $tool $place -Brc $exe } 'rbxmx'
    if ($hash -ne (Get-FileHash -LiteralPath $place).Hash -or
        $check.result.module_sha256 -ne (Get-FileHash -LiteralPath $module).Hash) {
        throw 'Overwrote input or output.'
    }

    $bad = Join-Path $root 'bad.rbxmx'
    $dest = Join-Path $root 'new.rbxlx'
    [IO.File]::WriteAllText($bad, $original.Replace('model/1-', 'model/2-'))
    Expect-Failure { & $tool $bad $dest -Brc $exe } 'brc verify failed.*digest'
    [IO.File]::WriteAllText($bad, '<roblox><Item class="Script"/></roblox>')
    Expect-Failure { & $tool $bad $dest -Brc $exe } 'brc verify failed'
    if (Test-Path -LiteralPath $dest) { throw 'Rejected module produced a place.' }
    if ($check.result.kind -eq 'scene') {
        & $tool $module $dest -FreezeStatic -Brc $exe | Out-Null
        if (![IO.File]::ReadAllText($dest).Contains('local freezeStatic = true')) { throw 'Missing freeze option.' }
    } else {
        Expect-Failure { & $tool $module $dest -FreezeStatic -Brc $exe } 'only applies to scenes'
    }

    # Fake only the on-disk installer layout. Use the actual release verifier.
    $env:BRC_HOME = $root
    $env:PATH = $PSHOME
    $key = 'a' * 64
    $kit = Join-Path $root "kits\$key"
    [void][IO.Directory]::CreateDirectory($kit)
    [void][IO.Directory]::CreateDirectory((Join-Path $root 'bin'))
    [IO.File]::Copy($exe, (Join-Path $kit 'brc.exe'))
    $launcher = Join-Path $root 'bin\brc.cmd'
    [IO.File]::WriteAllLines($launcher, [string[]]@('@rem BRC managed launcher', ('@"%~dp0..\kits\' + $key + '\brc.exe" %*')))
    $managed = & $tool $module (Join-Path $root 'managed.rbxlx')
    if ((Get-FileHash -LiteralPath $managed).Hash -ne $hash) { throw 'Managed layout mismatch.' }
    Write-Output "PASS $($PSVersionTable.PSVersion) $($check.result.kind) $hash"
} finally {
    $env:PATH = $previousPath
    $env:BRC_HOME = $previousHome
    if ((Split-Path $root) -eq (Get-Location).Path -and (Split-Path $root -Leaf) -match '^brc-studio-test-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $root -Recurse -Force
    }
}
