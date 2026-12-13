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
$stage = ".local/regenerate-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Force "$stage/tmp" | Out-Null
$env:TEMP = $env:TMP = (Resolve-Path "$stage/tmp").Path
& $blender -b --factory-startup --disable-autoexec -t 4 --python-exit-code 1 --python blender/reference.py -- "$stage/fixtures" *> "$stage/blender.log"
if ($LASTEXITCODE -ne 0) { Get-Content "$stage/blender.log" -Tail 20; throw 'Reference build failed' }
Write-Output "Staged references at $stage/fixtures"
python scripts/verify_reference.py "$stage/fixtures"
exit $LASTEXITCODE
