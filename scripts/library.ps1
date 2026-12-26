# Stage a new library fixture set. Never replace tracked fixtures.
param([switch]$FetchOnly)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/rebuild.ps1" -HelpersOnly
Set-Location "$PSScriptRoot/.."
$cache = '.local/library'
New-Item -ItemType Directory -Force "$cache/tmp", "$cache/glb" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$cache/tmp").Path
$sources = Get-Content -Raw assets/library/sources.json | ConvertFrom-Json
foreach ($entry in $sources.models.PSObject.Properties) {
    $model = $entry.Value
    $name = $model.name
    $path = "$cache/glb/$name.glb"
    Save-SampleGlb $sources.revision $name $path "$cache/tmp" $model.sha256
    Write-Output "Verified $path"
}
if ($FetchOnly) { return }

Invoke-FixtureBuild $cache 'library' 'Library'
exit $LASTEXITCODE
