# Use an independently verified digest and a fresh destination.
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$Sha256,
    [ValidateNotNullOrEmpty()][string]$Destination = 'brc-kit'
)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Destination) { throw "Choose a new directory" }
$archive = Join-Path (Get-Location) (".brc-" + [guid]::NewGuid().ToString("N") + ".zip")
try {
    if ($Source -match '^https://') {
        Invoke-WebRequest -Uri $Source -OutFile $archive -UseBasicParsing
    } elseif ($Source -match '://') {
        throw "Only HTTPS downloads are supported"
    } else {
        Copy-Item -LiteralPath $Source -Destination $archive
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Sha256) {
        throw "SHA-256 mismatch"
    }
    $folder = New-Item -ItemType Directory -Path $Destination
    Expand-Archive -LiteralPath $archive -DestinationPath $folder.FullName
    & (Join-Path $folder.FullName 'brc.exe') --version
    if ($LASTEXITCODE -ne 0) { throw "brc failed its version check" }
    Write-Output "Open $(Join-Path $folder.FullName 'START.md') to get started."
} finally {
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
}
