# No Studio launches. Exercise the runtime against a private registry with synthetic processes.
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot "../.local/test-$([guid]::NewGuid().ToString('N'))"
$placeKind = 'Benchmark'
$runtime = Join-Path $PSScriptRoot '../scripts/studio-runtime.ps1'
function Get-CimInstance { return $synthetic }
function New-TestRun($expiry, $source='Benchmark.rbxlx') {
    $id = [guid]::NewGuid().ToString('N')
    $dir = Join-Path $root $id
    [void][IO.Directory]::CreateDirectory($dir)
    $run = @{ Id=$id; WindowsSession=(Get-Process -Id $PID).SessionId; Observed=@(); LeaseMinutes=45; Source=$source }
    if ($expiry) { $run.ExpiresUtc = $expiry }
    $run | ConvertTo-Json | Set-Content "$dir/run.json"
    return $id
}
function Invoke-TestRun($Action, $RunId) { . $runtime -root $root }
$client = New-TestRun 1 'ClientProbe.rbxlx'
$clientRecord = "$root/$client/run.json"
$original = Get-Content -Raw $clientRecord
try { Invoke-TestRun Start; throw 'expected occupied slot' } catch {
    if ($_ -notmatch 'slot occupied') { throw }
}
foreach ($action in 'Status','Renew','Stop','Watch','Reap') {
    try { Invoke-TestRun $action $client; throw "accepted client for $action" } catch {
        if ($_ -notmatch 'Wrong Studio place kind') { throw }
    }
}
if (Invoke-TestRun Status) { throw 'client listed as benchmark' }
Invoke-TestRun Reap | Out-Null
if ((Get-Content -Raw $clientRecord) -cne $original) { throw 'client registration changed' }
$placeKind = 'ClientProbe'
$Owner = 'compiler-client'
try { Invoke-TestRun Stop $client; throw 'accepted unowned client' } catch {
    if ($_ -notmatch 'Wrong owner') { throw }
}
$run = $original | ConvertFrom-Json -AsHashtable
$run.Owner = $Owner
$run | ConvertTo-Json | Set-Content $clientRecord
Invoke-TestRun Stop $client | Out-Null
$placeKind = 'Benchmark'
$legacy = New-TestRun $null
$fresh = New-TestRun ([datetime]::UtcNow.AddMinutes(2).Ticks)
$expired = New-TestRun 1
Invoke-TestRun Renew $fresh
Invoke-TestRun Reap | Out-Null
if (Test-Path "$root/$expired") { throw 'expired record survived' }
if (!(Test-Path "$root/$legacy/run.json")) { throw 'legacy run removed' }
$status = Invoke-TestRun Status $fresh
if ($status.ExpiresUtc -lt [datetime]::UtcNow.AddMinutes(40)) { throw 'renew failed' }
Invoke-TestRun Stop $fresh | Out-Null
Invoke-TestRun Stop $legacy | Out-Null
Invoke-TestRun Watch $fresh
Remove-Item -LiteralPath "$root/session.lock"
Remove-Item -LiteralPath $root
'Session tests passed'

# Stub only process creation. Use the actual installed executable for version discovery.
function Start-Process {
    param($FilePath, $WindowStyle, [switch]$PassThru, $ArgumentList)
    if ($FilePath -like '*RobloxStudioBeta.exe' -and $failLaunch) { throw 'synthetic failure' }
    [pscustomobject]@{ Id=999999; StartTime=[datetime]::Now; HasExited=$false }
}
$LeaseMinutes = 45
$repo = $PSScriptRoot
$prepare = { $place = $runtime; $manifest = @{sha256='test'} }
$start = Invoke-TestRun Start
if (!$start.RunId -or $start.Place -notlike 'Benchmark-*.rbxlx') { throw 'missing run identity' }
$record = Join-Path $root "$($start.RunId)/run.json"
$info = Get-Content -Raw $record | ConvertFrom-Json
if ($info.Kind -ne 'Benchmark') { throw 'missing registration kind' }
$placeKind = 'ClientProbe'
try { Invoke-TestRun Stop $start.RunId; throw 'accepted benchmark as client' } catch {
    if ($_ -notmatch 'Wrong Studio place kind') { throw }
}
$placeKind = 'Benchmark'
$synthetic = [pscustomobject]@{
    ProcessId = $info.LaunchPid
    CreationDate = [datetime]::new($info.LaunchTicks, 'Utc')
    Name = 'RobloxStudioBeta.exe'
    CommandLine = '-localPlaceFile "' + (Join-Path $root "$($start.RunId)/$($start.Place)") + '"'
}
& {
    function Get-Process($Id) {
        if ($Id -eq $PID) { return Microsoft.PowerShell.Management\Get-Process -Id $PID }
        if ($Id -ne $info.LaunchPid) { throw 'unexpected process lookup' }
        $editor = [pscustomobject]@{
            ProcessName='RobloxStudioBeta'; StartTime=$synthetic.CreationDate; SessionId=$info.WindowsSession
            SafeHandle=@{IsInvalid=$false}; HasExited=$false; MainWindowTitle=$start.Place
        }
        $editor | Add-Member ScriptMethod Dispose {}
        $editor
    }
    if ((Invoke-TestRun Status $start.RunId).ProcessIds.Count -ne 1) { throw 'owned process missed' }
}
$synthetic.CreationDate = $synthetic.CreationDate.AddSeconds(1)
if ((Invoke-TestRun Status $start.RunId).ProcessIds.Count) { throw 'recycled PID accepted' }
$synthetic = $null
$info.ExpiresUtc = 1
$info | ConvertTo-Json | Set-Content $record
Invoke-TestRun Watch $start.RunId
if (Test-Path $record) { throw 'watcher missed expiry' }
$failLaunch = $true
try { Invoke-TestRun Start; throw 'expected failure' } catch {
    if ($_ -notmatch 'synthetic failure') { throw }
}
if (Get-ChildItem -LiteralPath $root -Directory) { throw 'failed launch leaked a run' }
Remove-Item -LiteralPath "$root/session.lock"
Remove-Item -LiteralPath $root
'Launch tests passed'
