# Use an independently verified digest and a fresh destination.
param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$Sha256,
    [ValidateNotNullOrEmpty()][string]$Destination = 'brc-kit'
)
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $Destination) { throw "Choose a new directory" }
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination).TrimEnd('\', '/')
$parent = [IO.Path]::GetDirectoryName($target)
$tmp = Join-Path $parent (".brc-" + [guid]::NewGuid().ToString("N"))
[void][IO.Directory]::CreateDirectory($tmp)
$archive = Join-Path $tmp 'source.zip'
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
    # Keep a failed extraction or version check out of the requested folder.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stage = Join-Path $tmp 'kit'
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $stage)
    $version = & (Join-Path $stage 'brc.exe') --version
    if ($LASTEXITCODE -ne 0 -or $version -cnotmatch '^brc \d+\.\d+\.\d+$') {
        throw "brc failed its version check"
    }
    [IO.Directory]::Move($stage, $target)
    Write-Output "Installed $version at $target"
    Write-Output "Open $(Join-Path $target 'START.md') to get started."
} finally {
    if ([IO.Path]::GetDirectoryName($tmp) -eq $parent) {
        Remove-Item -LiteralPath $tmp -Recurse -Force
    }
}
