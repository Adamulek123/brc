# Download to an ignored cache and rebuild in a fresh staging directory.
param([switch]$FetchOnly,[switch]$Native)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/rebuild.ps1" -HelpersOnly
Set-Location "$PSScriptRoot/.."
$cache = '.local/rigs'
New-Item -ItemType Directory -Force "$cache/tmp", "$cache/glb" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$cache/tmp").Path
$sources = Get-Content -Raw assets/rigs/sources.json | ConvertFrom-Json
foreach ($entry in $sources.models.PSObject.Properties) {
    $name = $entry.Name
    if (-not $Native -and $name -notin $sources.clips.PSObject.Properties.Value.model) { continue }
    $path = "$cache/glb/$name.glb"
    Save-SampleGlb $sources.revision $name $path "$cache/tmp" $entry.Value
    Write-Output "Verified $path"
}
if ($FetchOnly) { return }

Invoke-FixtureBuild $cache 'rigs' 'Rig'
exit $LASTEXITCODE
