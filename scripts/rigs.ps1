# Download to an ignored cache and rebuild in a fresh staging directory.
param([switch]$FetchOnly,[switch]$Native)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
$cache = '.local/rigs'
New-Item -ItemType Directory -Force "$cache/tmp", "$cache/glb" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$cache/tmp").Path
$sources = Get-Content -Raw assets/rigs/sources.json | ConvertFrom-Json
$base = "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/$($sources.revision)/Models"
foreach ($entry in $sources.models.PSObject.Properties) {
    $name = $entry.Name
    if (-not $Native -and $name -notin $sources.clips.PSObject.Properties.Value.model) { continue }
    $path = "$cache/glb/$name.glb"
    if (-not (Test-Path -LiteralPath $path)) {
        $download = "$cache/tmp/$name-$([guid]::NewGuid().ToString('N')).part"
        Invoke-WebRequest "$base/$name/glTF-Binary/$name.glb" -OutFile $download
        if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $entry.Value) {
            throw "Unexpected download digest for $name. Check provenance."
        }
        Move-Item -LiteralPath $download -Destination $path
    }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $entry.Value) {
        throw "Unexpected cached digest for $name. Check provenance."
    }
    Write-Output "Verified $path"
}
if ($FetchOnly) { return }

$blender = $env:BLENDER
if (-not $blender) {
    $blender = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" |
        Select-Object -First 1).FullName
}
if (-not $blender) { throw 'Set BLENDER to the Blender 4.5 executable.' }
$stage = "$cache/build-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory "$stage/tmp" -Force | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$stage/tmp").Path
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/rigs.py -- "$stage/fixtures" *> "$stage/blender.log"
if ($LASTEXITCODE -ne 0) { Get-Content "$stage/blender.log" -Tail 20; throw 'Rig build failed' }
Write-Output "Staged references at $stage/fixtures"
python assets/rigs/verify.py "$stage/fixtures"
exit $LASTEXITCODE
