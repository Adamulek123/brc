# Download locked sources and stage an independent copy. Never replace goldens.
param([switch]$FetchOnly)
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
$pack = Get-Content -Raw assets/complex/sources.json | ConvertFrom-Json
$folder = '.local/complex'
New-Item -ItemType Directory -Force "$folder/tmp" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$folder/tmp").Path
foreach ($item in $pack.models.PSObject.Properties) {
    $model = $item.Value
    $name = $model.name
    $path = "$folder/$name.glb"
    if (-not (Test-Path -LiteralPath $path)) {
        $part = "$folder/tmp/$name-$([guid]::NewGuid().ToString('N')).part"
        $url = "https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/$($pack.revision)/Models/$name/glTF-Binary/$name.glb"
        Invoke-WebRequest $url -OutFile $part
        if ((Get-FileHash -LiteralPath $part).Hash -ne $model.sha256) {throw "Digest mismatch for $name"}
        Move-Item -LiteralPath $part -Destination $path
    }
    if ((Get-FileHash -LiteralPath $path).Hash -ne $model.sha256) {throw "Digest mismatch for $path"}
}
if ($FetchOnly) {return}
$blender = $env:BLENDER
if (!$blender) {
    $blender = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" |
        Select-Object -First 1).FullName
}
if (!$blender) {throw 'Set BLENDER to the Blender 4.5 executable.'}
$stage = "$folder/build-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory "$stage" | Out-Null
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/complex.py -- "$stage/fixtures" *> "$stage/blender.log"
if ($LASTEXITCODE) {Get-Content "$stage/blender.log" -Tail 15; throw 'Complex build failed'}
Write-Output "Staged references at $stage/fixtures"
python scripts/verify_reference.py "$stage/fixtures" --pack complex
if ($LASTEXITCODE) {throw 'Complex fixture drift'}
