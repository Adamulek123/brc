# Download locked sources and stage an independent copy. Never replace goldens.
param([switch]$FetchOnly)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/rebuild.ps1" -HelpersOnly
Set-Location "$PSScriptRoot/.."
$pack = Get-Content -Raw assets/complex/sources.json | ConvertFrom-Json
$folder = '.local/complex'
New-Item -ItemType Directory -Force "$folder/tmp" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$folder/tmp").Path
foreach ($item in $pack.models.PSObject.Properties) {
    $model = $item.Value
    $name = $model.name
    $path = "$folder/$name.glb"
    Save-SampleGlb $pack.revision $name $path "$folder/tmp" $model.sha256
}
if ($FetchOnly) { return }

$blender = Get-BlenderExecutable
$stage = "$folder/build-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory "$stage" | Out-Null
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/complex.py -- "$stage/fixtures" *> "$stage/blender.log"
if ($LASTEXITCODE) {Get-Content "$stage/blender.log" -Tail 15; throw 'Complex build failed'}
Write-Output "Staged references at $stage/fixtures"
python scripts/verify_reference.py "$stage/fixtures" --pack complex
if ($LASTEXITCODE) {throw 'Complex fixture drift'}
