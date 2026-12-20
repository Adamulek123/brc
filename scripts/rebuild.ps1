# Regenerate to a staging directory. Never update tracked fixtures or baselines here.
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot/.."
$blender = $env:BLENDER
if (-not $blender) {
    $blender = (Get-ChildItem "$env:LOCALAPPDATA/Programs/Blender Foundation/*4.5*/blender.exe" |
        Select-Object -First 1).FullName
}
if (-not $blender) { throw 'Set BLENDER to the Blender 4.5 executable.' }
$asset = 'assets/Avocado.glb'
if (-not (Test-Path -LiteralPath $asset)) {
    Invoke-WebRequest 'https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/main/Models/Avocado/glTF-Binary/Avocado.glb' -OutFile $asset
}
if ((Get-FileHash $asset).Hash -ne 'ccc9c3ce56423720b09399c2351537207cd5a65f859f9e6e2f30922762f3abd4') {
    throw 'Unexpected Avocado hash. Check provenance before rebuilding.'
}
foreach ($pack in 'library','rigs','complex') {
    & "$PSScriptRoot/$pack.ps1" -FetchOnly
}
$stage = ".local/regenerate-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force "$stage/tmp" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$stage/tmp").Path
foreach ($generator in 'camera','reference','effects','fabrics','library','lights','rigs','complex') {
    $folder = if ($generator -eq 'camera') { 'camera' } else { 'fixtures' }
    Write-Output "Rendering $generator"
    & $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python "blender/$generator.py" -- "$stage/$folder" *> "$stage/$generator.log"
    if ($LASTEXITCODE -ne 0) { Get-Content "$stage/$generator.log" -Tail 20; throw "Failed to render $generator" }
}
if ((Get-FileHash camera/cycles4.bin).Hash -ne (Get-FileHash "$stage/camera/cycles4.bin").Hash) {
    throw 'The Blender camera sampling pattern changed. Inspect the staged calibration.'
}
Write-Output "Staged references at $stage/fixtures"
python scripts/verify_reference.py "$stage/fixtures"
exit $LASTEXITCODE
